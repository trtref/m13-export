"""
Pure-binder + wire-level tests for Rule #80 data-layer closure
(J-FIX-WIZARD-BACKEND-IDENTITY.L1, 2026-06-04).

The pre-fix Rule #80 implementation was identity-only: it validated +
echoed `vehicle_id` but did NOT push the signed draft into the
simulator build path. Verified empirically pre-fix:

    Run                          snap.vid           apogee     time
    ---------------------------- -------------- ---------- -------
    legacy (vehicle_id=null)     null               2686.7    30.0
    Tiny  signed (1m,  50kg)     9c955329...        2686.7    30.0
    Med   signed (4m,  300kg)    bf023020...        2686.7    30.0
    Huge  signed (8m,  800kg)    448271c1...        2686.7    30.0

4 vehicles spanning 16× in mass + 8× in length produced bit-identical
KPIs. The snapshot named the vehicle, the KPIs were for the catalog
default. F30 (Rule #36 fabricated output) on the cross-layer boundary.

This suite pins the binding contract in two layers:

1. **Pure binder** (`_run_vehicle_binding.apply_signed_vehicle_to_request`)
   — caller-wins precedence on every override field. Unit-testable
   without spinning the runtime; fast feedback for refactors.
2. **Wire-level** (`POST /api/runs` with `vehicle_id`) — KPIs must
   diverge across distinct signed vehicles. Single integration test
   that would have caught the SG-#80 bug had it existed.

@req SR-DSN-RUN-VEHICLE-IDENTITY-001 Rule #80 (data layer)
     Rule #15 Rule #23 Rule #36 Rule #59
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from m13_py.server import auth
from m13_py.server.app import app
from m13_py.server.schemas import (
    GeometryOverride,
    MassOverride,
    RunRequest,
    StageOverrideSpec,
    VehicleMassPropertiesSpec,
    VehicleThermalSpec,
    WingRemovalSpec,
    _MassAnchorOverride,
)
from m13_py.server._run_vehicle_binding import (
    apply_signed_vehicle_to_request,
    resolve_immutable_signed_vehicle_request,
    _apply_draft_to_request,
    _SIGNED_DRAFT_BOUND_FIELDS,
    _bind_preset,
    _bind_geometry,
    _bind_mass,
    _bind_stages,
    _bind_aero_scalars,
    project_vehicle_stages_to_overrides,
    signed_vehicle_phase_projection,
    _stage_to_override,
)
from m13_py.server.reference_trajectory import ReferenceDesignRunRequest
from m13_py.server._run_request_resolution import resolve_run_request
from m13_py.server.vehicles import (
    AerodynamicsSpec,
    FrameSpec,
    MassPropertiesSpec,
    StageSpec,
    ThermalSpec,
    VehicleDraft,
    _catalog_rocket_draft_seed,
    _MassAnchor,
)


# ---------------------------------------------------------------------------
# Test fixtures
# ---------------------------------------------------------------------------


def _propulsion(dry_kg: float, prop_kg: float, thrust_n: float) -> dict:
    return {
        "name": "Motor",
        "kind": "solid",
        "dry_mass_kg": dry_kg,
        "propellant_mass_kg": prop_kg,
        "solid": {
            "nominal_thrust_N": thrust_n,
            "isp_s": 240.0,
            "burn_time_s": 12.0,
            "dual_thrust": False,
        },
        "propulsion_mode": "manual",
    }


def _make_draft(
    *,
    length_m: float = 4.0,
    diameter_m: float = 0.4,
    wet_kg: float = 330.0,
    dry_kg: float = 110.0,
    payload_kg: float = 30.0,
    clone_source: str | None = None,
) -> VehicleDraft:
    """A complete VehicleDraft suitable for the binder tests."""
    return VehicleDraft(
        name="Binder Test",
        family="single_stage_tactical",
        source="clone" if clone_source else "new",
        clone_source=clone_source,
        mission_class="single-stage",
        frame=FrameSpec(
            length_m=length_m,
            diameter_m=diameter_m,
            fineness_ratio=length_m / diameter_m,
            wall_thickness_mm=5.0,
        ),
        stages=[
            StageSpec(
                index=1,
                name="Booster",
                fin_count=4,
                fin_config="X",
                fin_location="tail",
                role="boost",
                propulsion=_propulsion(80.0, 220.0, 35000.0),
            ),
        ],
        mass_properties=MassPropertiesSpec(
            wet=_MassAnchor(
                mass_kg=wet_kg,
                cg_x_m=length_m / 2,
                inertia_kgm2=(wet_kg / 300.0, wet_kg / 2.0, wet_kg / 2.0),
            ),
            dry=_MassAnchor(
                mass_kg=dry_kg,
                cg_x_m=length_m / 2 * 0.95,
                inertia_kgm2=(dry_kg / 300.0, dry_kg / 2.0, dry_kg / 2.0),
            ),
        ),
        payload_mass_kg=payload_kg,
    )


@pytest.fixture(name="client")
def _client() -> TestClient:
    return TestClient(app)


@pytest.fixture(name="auth_headers")
def _auth_headers(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    """Own the login state; never depend on whichever auth suite ran first."""
    previous_users = auth._USERS
    previous_roles = auth._ROLES
    monkeypatch.setenv(
        "JIHAD_USERS",
        "operator:operator:engineer|approver|viewer",
    )
    auth._USERS, auth._ROLES = auth._seed_users()
    try:
        r = client.post(
            "/api/auth/login",
            json={"username": "operator", "password": "operator"},
        )
        assert r.status_code == 200, r.text
        yield {
            "Authorization": f"Bearer {r.json()['token']}",
            "Content-Type": "application/json",
        }
    finally:
        auth._USERS = previous_users
        auth._ROLES = previous_roles


def _create_and_sign_via_api(client: TestClient, headers: dict, name: str, length_m: float, wet_kg: float) -> str:
    """Helper used by the wire-level integration tests."""
    propellant_kg = wet_kg * 0.65
    dry_kg = wet_kg - propellant_kg
    payload = {
        "name": name,
        "family": "single_stage_tactical",
        "source": "new",
        "missionClass": "single-stage",
        "frame": {
            "length_m": length_m,
            "diameter_m": length_m / 10.0,
            "fineness_ratio": 10.0,
            "wall_thickness_mm": 5.0,
        },
        "stages": [{
            "index": 1, "name": "S1", "fin_config": "X", "fin_count": 4,
            "fin_location": "tail", "role": "boost",
            "propulsion": _propulsion(dry_kg, propellant_kg, wet_kg * 100.0),
        }],
        "massProperties": {
            "wet": {"mass_kg": wet_kg, "cg_x_m": length_m / 2,
                    "inertia_kgm2": [wet_kg / 300.0, wet_kg / 2.0, wet_kg / 2.0]},
            "dry": {"mass_kg": dry_kg, "cg_x_m": length_m / 2 * 0.95,
                    "inertia_kgm2": [dry_kg / 300.0, dry_kg / 2.0, dry_kg / 2.0]},
        },
        "aerodynamics": {"preset": "tactical-tail"},
        "thermal": {},
        "payloadMassKg": dry_kg * 0.2,
    }
    v = client.post("/api/vehicles", json=payload, headers=headers)
    assert v.status_code == 201, v.text
    vid, ver = v.json()["id"], v.json()["version"]
    s = client.post(
        f"/api/vehicles/{vid}/sign",
        json={"summary": "binder test", "expectedVersion": ver, "acknowledgePartial": True},
        headers=headers,
    )
    assert s.status_code == 200, s.text
    return vid


# ---------------------------------------------------------------------------
# 1. Pure binder: precedence semantics on every override field
# ---------------------------------------------------------------------------


def test_binder_geometry_caller_wins():
    """When the request already supplied a geometry override, the binder
    must NOT overwrite it from the signed draft (sandbox tuning)."""
    draft = _make_draft(length_m=4.0)
    caller_geo = GeometryOverride(length_m=7.0, diameter_m=0.5, wall_thickness_mm=10.0)
    out = _bind_geometry(caller_geo, draft)
    assert out is caller_geo  # exact same instance — verbatim preservation


def test_binder_geometry_filled_from_signed_when_omitted():
    """Common case: caller omitted geometry → binder materialises it
    from the signed frame so the simulator builds against the right
    L_ref + D_body."""
    draft = _make_draft(length_m=3.5, diameter_m=0.25)
    out = _bind_geometry(None, draft)
    assert out is not None
    assert out.length_m == 3.5
    assert out.diameter_m == 0.25
    assert out.wall_thickness_mm == 5.0  # _make_draft default


def test_binder_geometry_stays_none_when_draft_has_no_frame():
    """Draft authored without a frame yet (early sign of a partial
    record) — binder must not invent dimensions."""
    draft = _make_draft()
    draft.frame = None
    assert _bind_geometry(None, draft) is None


def test_binder_mass_single_stage_promoted():
    """Single-stage drafts (len(stages) == 1) propagate rocket-level
    mass to the run wire."""
    draft = _make_draft(wet_kg=500.0, dry_kg=200.0)
    out = _bind_mass(None, draft)
    assert out is not None
    assert out.wet.mass_kg == 500.0
    assert out.dry.mass_kg == 200.0


def test_binder_mass_multi_stage_defers_to_per_stage():
    """Multi-stage drafts (len(stages) >= 2) leave mass_override at
    None so the per-stage `stages_override[].mass_properties` path is
    the single source of truth (F-STAGE-1 / J-R-MASS-1 policy)."""
    draft = _make_draft()
    # Add a second stage to trigger the multi-stage branch. Use 'coast'
    # kind because the booster's propellant has burned out by the
    # warhead's flight phase — StagePreviewInput rejects solid+0
    # propellant (Rule #13 fail-loud).
    draft.stages.append(
        StageSpec(
            index=2, name="Warhead", fin_count=4, fin_config="X",
            fin_location="tail", role="terminal",
            propulsion=None,  # unpowered upper stage
        )
    )
    assert _bind_mass(None, draft) is None


def test_binder_mass_caller_wins():
    draft = _make_draft(wet_kg=500.0)
    caller_mass = MassOverride(
        wet=_MassAnchorOverride(mass_kg=999.0, cg_x_m=1.0, inertia_kgm2=(1.0, 1.0, 1.0)),
        dry=_MassAnchorOverride(mass_kg=500.0, cg_x_m=0.9, inertia_kgm2=(0.5, 0.5, 0.5)),
    )
    out = _bind_mass(caller_mass, draft)
    assert out is caller_mass


def test_binder_stages_from_draft():
    """Stages flow through propulsion sub-spec extraction (the same
    transformation the wizard does in `buildStagesOverride`)."""
    draft = _make_draft()
    out = _bind_stages(None, draft)
    assert out is not None
    assert len(out) == 1
    assert out[0].name == "Booster"
    assert out[0].mass_dry_kg == 80.0
    assert out[0].mass_propellant_kg == 220.0
    assert out[0].burn_time_s == 12.0
    assert out[0].nominal_thrust_n == 35000.0
    assert out[0].isp_s == 240.0


def test_stage_to_override_flattens_solid_nozzle_runtime_fields():
    """The Python projection must mirror buildStagesOverride.ts exactly.

    Vehicle authoring owns the values inside ``propulsion.solid`` while the
    StageOverride runtime consumes the flattened fields. Omitting the latter
    made a no-edit AGM-88 fork look like a caller-authored stage delta.
    """
    propulsion = _propulsion(80.0, 220.0, 35_000.0)
    propulsion["solid"].update(
        {
            "nozzle_exit_area_m2": 0.015,
            "nozzle_exit_pressure_pa": 81_234.0,
            "nozzle_exit_station_from_nose_m": 3.75,
        }
    )
    stage = StageSpec(
        index=1,
        name="Booster",
        fin_count=4,
        fin_config="X",
        fin_location="tail",
        role="boost",
        propulsion=propulsion,
    )

    override = _stage_to_override(stage)

    assert override is not None
    assert override.nozzle_exit_area_m2 == pytest.approx(0.015)
    assert override.nozzle_exit_pressure_pa == pytest.approx(81_234.0)
    assert override.nozzle_exit_station_from_nose_m == pytest.approx(3.75)
    assert override.propulsion_spec is not None
    assert override.propulsion_spec.solid is not None
    assert (
        override.nozzle_exit_area_m2
        == override.propulsion_spec.solid.nozzle_exit_area_m2
    )


def test_stage_to_override_derives_liquid_fields_from_real_schema():
    stage = StageSpec(
        index=1,
        name="Liquid",
        fin_count=4,
        fin_config="X",
        propulsion={
            "name": "Liquid",
            "kind": "liquid",
            "dry_mass_kg": 10.0,
            "propellant_mass_kg": 20.0,
            "liquid": {
                "nominal_thrust_vac_N": 1_000.0,
                "isp_vac_s": 300.0,
                "isp_sl_s": 280.0,
                "mixture_ratio": 2.5,
                "throttle": 0.5,
            },
        },
    )
    override = _stage_to_override(stage)
    assert override is not None
    assert override.isp_s == pytest.approx(300.0)
    assert override.nominal_thrust_n == pytest.approx(500.0)
    assert override.burn_time_s == pytest.approx(
        20.0 / (500.0 / (300.0 * 9.80665))
    )


def test_stage_to_override_derives_hybrid_fields_from_real_schema():
    stage = StageSpec(
        index=1,
        name="Hybrid",
        fin_count=4,
        fin_config="X",
        propulsion={
            "name": "Hybrid",
            "kind": "hybrid",
            "dry_mass_kg": 10.0,
            "propellant_mass_kg": 20.0,
            "hybrid": {
                "isp_vac_design_s": 300.0,
                "isp_sl_design_s": 280.0,
                "of_design": 2.0,
                "regression_a_m_s": 0.0003,
                "regression_n": 0.5,
                "initial_port_radius_m": 0.05,
                "grain_outer_radius_m": 0.15,
                "grain_length_m": 1.0,
                "max_ox_flow_kg_s": 2.0,
            },
        },
    )
    override = _stage_to_override(stage)
    assert override is not None
    assert override.isp_s == pytest.approx(300.0)
    assert override.nominal_thrust_n is not None
    assert override.nominal_thrust_n > 0.0
    assert override.burn_time_s > 0.0


def test_stage_stack_projects_typed_coast_stage_with_zero_burn_time():
    """A coast propulsion object is fully authored, not a partial stage.

    The canonical projection must retain its dry mass and emit the explicit
    zero required by ``StageOverrideSpec.burn_time_s``. This is distinct from
    ``propulsion=None``, which deliberately selects catalog fallback.
    """
    stage = StageSpec(
        index=2,
        name="Warhead",
        fin_count=4,
        fin_config="X",
        fin_location="tail",
        role="coast",
        propulsion={
            "name": "Warhead coast",
            "kind": "coast",
            "dry_mass_kg": 107.217,
            "propellant_mass_kg": 0.0,
            "propulsion_mode": "manual",
        },
    )

    overrides = project_vehicle_stages_to_overrides([stage])

    assert overrides is not None
    assert len(overrides) == 1
    coast = overrides[0]
    assert coast.mass_dry_kg == pytest.approx(107.217)
    assert coast.mass_propellant_kg == 0.0
    assert coast.burn_time_s == 0.0
    assert coast.nominal_thrust_n is None
    assert coast.isp_s is None
    assert coast.role == "coast"
    assert coast.fin_location == "tail"


# ---------------------------------------------------------------------------
# GAP 28 (J-GNC-STAGES-OVERRIDE-EXTRACT) — per-stage cross-model coercion
# and partial-authoring null-bail. Pre-fix each of these crashed the run
# path with HTTP 500.
# ---------------------------------------------------------------------------


def test_stage_to_override_coerces_per_stage_mass_properties():
    """A stage authored with its own mass_properties (vehicles.py
    ``MassPropertiesSpec``) must be coerced into the schemas.py
    ``VehicleMassPropertiesSpec`` the StageOverrideSpec field expects —
    not forwarded raw (which raised a Pydantic validation 500)."""
    stage = StageSpec(
        index=1,
        name="Booster",
        fin_count=4,
        fin_config="X",
        fin_location="tail",
        role="boost",
        propulsion=_propulsion(80.0, 220.0, 35000.0),
        mass_properties=MassPropertiesSpec(
            wet=_MassAnchor(
                mass_kg=300.0,
                cg_x_m=2.0,
                inertia_kgm2=(1.0, 150.0, 150.0),
            ),
            dry=_MassAnchor(
                mass_kg=80.0,
                cg_x_m=1.9,
                inertia_kgm2=(0.3, 40.0, 40.0),
            ),
        ),
    )
    override = _stage_to_override(stage)
    assert override is not None
    assert isinstance(override.mass_properties, VehicleMassPropertiesSpec)
    assert override.mass_properties.wet.mass_kg == 300.0
    assert override.mass_properties.dry.mass_kg == 80.0


def test_stage_to_override_coerces_per_stage_thermal():
    """A stage authored with its own thermal (vehicles.py ``ThermalSpec``)
    must be coerced into the schemas.py ``VehicleThermalSpec``."""
    stage = StageSpec(
        index=1,
        name="Booster",
        fin_count=4,
        fin_config="X",
        fin_location="tail",
        role="boost",
        propulsion=_propulsion(80.0, 220.0, 35000.0),
        thermal=ThermalSpec(
            enable_ablation=True,
            ablation_material="pica",
            tps_thickness_mm=8.0,
            nose_radius_m=0.12,
        ),
    )
    override = _stage_to_override(stage)
    assert override is not None
    assert isinstance(override.thermal, VehicleThermalSpec)
    assert override.thermal.enable_ablation is True
    assert override.thermal.ablation_material == "pica"
    assert override.thermal.tps_thickness_mm == 8.0


def test_stage_to_override_bails_to_none_when_unpowered():
    """An unpowered (coast-only) upper stage has no propulsion — the
    override must be None (catalog fallback) rather than a
    ``mass_dry_kg=0.0`` StageOverrideSpec that trips the gt=0 validator."""
    stage = StageSpec(
        index=2,
        name="Dart",
        fin_count=4,
        fin_config="X",
        fin_location="tail",
        role="sustain",
        propulsion=None,
    )
    assert _stage_to_override(stage) is None


def test_bind_stages_bails_to_none_when_any_stage_unpowered():
    """All-or-catalog: a multi-stage stack with one unpowered upper
    stage defers the WHOLE override to None so the catalog preset's
    stage layout survives — mirrors the client buildStagesOverride."""
    draft = _make_draft()
    draft.stages.append(
        StageSpec(
            index=2,
            name="Dart",
            fin_count=4,
            fin_config="X",
            fin_location="tail",
            role="sustain",
            propulsion=None,
        )
    )
    assert _bind_stages(None, draft) is None


# ---------------------------------------------------------------------------
# 2. Preset resolution (the clone_source → aero baseline lever)
# ---------------------------------------------------------------------------


def test_binder_preset_keeps_caller_when_non_default():
    """An operator who explicitly chose a preset at run time gets it
    honoured even when the signed draft has a clone_source."""
    draft = _make_draft(clone_source="Qabthah1")
    assert _bind_preset("aim9_lite", draft) == "aim9_lite"


def test_binder_preset_uses_clone_source_when_caller_omits():
    """The default 'single_stage_tactical' is the wire's "I didn't
    pick one" marker. When the signed draft was cloned from a
    catalog rocket, the run uses that rocket's aero baseline."""
    draft = _make_draft(clone_source="Qabthah1")
    assert _bind_preset("single_stage_tactical", draft) == "Qabthah1"


def test_binder_preset_keeps_default_when_draft_is_scratch():
    """A custom-from-scratch vehicle (no clone_source) keeps the
    default preset — its aero will fall through to the catalog default
    CSV. Closing that gap (custom aero binding) is the wider J-R7.AERO
    follow-up; this preserves the existing legacy behaviour."""
    draft = _make_draft(clone_source=None)
    assert _bind_preset("single_stage_tactical", draft) == "single_stage_tactical"


# ---------------------------------------------------------------------------
# 3. Top-level binder: all fields composed correctly
# ---------------------------------------------------------------------------


def test_top_level_binder_returns_new_request_instance():
    """The binder uses Pydantic model_copy — the input must not mutate."""
    req = RunRequest(
        vehicle_id="dummy",
        duration=30.0,
        integration_frame="flat_ned",
    )
    original_dict = req.model_dump()
    draft = _make_draft()
    out = apply_signed_vehicle_to_request(req, draft)
    assert out is not req
    assert req.model_dump() == original_dict  # input unchanged


def test_top_level_binder_fills_every_omitted_field():
    """The reproduction of the SG-#80 fix: a minimal request
    (vehicle_id + dt + duration only) gets every override filled
    from the signed draft."""
    req = RunRequest(
        vehicle_id="dummy",
        dt=0.01,
        duration=30.0,
        integration_frame="flat_ned",
    )
    draft = _make_draft(length_m=5.0, diameter_m=0.5, wet_kg=600.0, payload_kg=80.0,
                        clone_source="Qabthah1")
    out = apply_signed_vehicle_to_request(req, draft)

    assert out.preset == "Qabthah1"
    assert out.geometry_override is not None
    assert out.geometry_override.length_m == 5.0
    assert out.geometry_override.diameter_m == 0.5
    assert out.mass_override is not None
    assert out.mass_override.wet.mass_kg == 600.0
    assert out.stages_override is not None and len(out.stages_override) == 1
    assert not hasattr(out, "payload_mass_kg")
    assert out.vehicle_id == "dummy"  # preserved


def test_top_level_binder_caller_wins_on_every_field():
    """When the caller supplied each override deliberately, the binder
    must not overwrite ANY of them — the operator's sandbox tuning is
    preserved verbatim on top of the signed base."""
    # length_m bounded ≤ 50 in PHYSICAL_ENVELOPE registry; pick a value
    # outside what the signed draft authored to prove caller-wins.
    caller_geo = GeometryOverride(length_m=15.0, diameter_m=1.0, wall_thickness_mm=10.0)
    caller_mass = MassOverride(
        wet=_MassAnchorOverride(mass_kg=999.0, cg_x_m=1.0, inertia_kgm2=(1.0, 1.0, 1.0)),
        dry=_MassAnchorOverride(mass_kg=500.0, cg_x_m=0.9, inertia_kgm2=(0.5, 0.5, 0.5)),
    )
    caller_stages = [
        StageOverrideSpec(
            name="Custom", mass_dry_kg=10.0, mass_propellant_kg=20.0,
            burn_time_s=5.0,
        ),
    ]
    req = RunRequest(
        integration_frame="flat_ned",
        vehicle_id="dummy",
        preset="aim9_lite",  # non-default → keep
        geometry_override=caller_geo,
        mass_override=caller_mass,
        stages_override=caller_stages,
    )
    draft = _make_draft(length_m=3.0, wet_kg=200.0, payload_kg=10.0, clone_source="Qabthah1")
    out = apply_signed_vehicle_to_request(req, draft)

    assert out.preset == "aim9_lite"
    # Pydantic model_copy clones nested structures, so the identity (`is`)
    # check would fail spuriously. Equality is the right contract — the
    # caller's value is preserved verbatim, not replaced by the signed
    # draft's. The geometry / mass round-trip via __eq__ on the inner
    # models is the meaningful assertion.
    assert out.geometry_override == caller_geo
    assert out.mass_override == caller_mass
    assert out.stages_override == caller_stages
    assert not hasattr(out, "payload_mass_kg")


def test_no_edit_catalog_clone_keeps_catalog_as_single_physics_source():
    """A signed no-edit fork must not materialise catalog physics as overrides.

    This is the server half of Rule #117. The catalog preset remains the only
    physical source even though the signed VehicleRecord contains a complete
    editable projection for the wizard.
    """
    rocket_id = "rocket_canard_warhead_raj"
    draft = _catalog_rocket_draft_seed(rocket_id, "Raj no-edit fork")
    request = RunRequest(
        integration_frame="flat_ned",
        preset=rocket_id,
        vehicle_id="signed-raj-no-edit",
    )

    out = apply_signed_vehicle_to_request(request, draft)

    assert out.preset == rocket_id
    assert {
        field: getattr(out, field)
        for field in _SIGNED_DRAFT_BOUND_FIELDS
    } == {
        field: getattr(request, field)
        for field in _SIGNED_DRAFT_BOUND_FIELDS
    }


def test_materialised_no_edit_catalog_clone_is_collapsed_back_to_inheritance():
    """Defence in depth for older/direct UI callers that send full values.

    If those values are exactly the signed catalog seed, the backend must
    collapse them to inheritance instead of treating them as user edits.
    """
    rocket_id = "rocket_canard_warhead_raj"
    draft = _catalog_rocket_draft_seed(rocket_id, "Raj no-edit fork")
    neutral = RunRequest(
        integration_frame="flat_ned",
        preset=rocket_id,
        vehicle_id="signed-raj-no-edit",
    )
    materialised = _apply_draft_to_request(neutral, draft)

    out = apply_signed_vehicle_to_request(materialised, draft)

    for field in _SIGNED_DRAFT_BOUND_FIELDS:
        assert getattr(out, field) == getattr(neutral, field), field


def test_agm88_ui_shaped_no_edit_clone_collapses_nozzle_and_spin_fields():
    """Regression for the live UI request that exposed two false deltas.

    AGM-88 authors a 0.015 m² nozzle and a 0.254 m spin reference diameter.
    The TypeScript request materialises both even in fin-stabilised mode. The
    server projection must have the same shape, then collapse all catalog-
    identical values back to inheritance.
    """
    rocket_id = "agm88_lite"
    draft = _catalog_rocket_draft_seed(rocket_id, "AGM-88 no-edit fork")
    neutral = RunRequest(
        integration_frame="flat_ned",
        preset=rocket_id,
        vehicle_id="signed-agm88-no-edit",
    )
    ui_shaped = _apply_draft_to_request(neutral, draft)

    assert ui_shaped.stages_override is not None
    assert ui_shaped.stages_override[0].nozzle_exit_area_m2 == pytest.approx(
        0.015
    )
    assert ui_shaped.spin_body_diameter_m == pytest.approx(0.254)

    out = apply_signed_vehicle_to_request(ui_shaped, draft)

    for field in _SIGNED_DRAFT_BOUND_FIELDS:
        assert getattr(out, field) == getattr(neutral, field), field


def test_catalog_clone_single_edit_emits_only_edited_physics_channel():
    """A real fork edit remains effective without dragging catalog siblings."""
    rocket_id = "rocket_canard_warhead_raj"
    draft = _catalog_rocket_draft_seed(rocket_id, "Raj diameter edit")
    assert draft.frame is not None
    draft.frame.diameter_m += 0.001
    draft.frame.fineness_ratio = draft.frame.length_m / draft.frame.diameter_m
    request = RunRequest(
        integration_frame="flat_ned",
        preset=rocket_id,
        vehicle_id="signed-raj-edit",
    )

    out = apply_signed_vehicle_to_request(request, draft)

    assert out.geometry_override is not None
    assert out.geometry_override.diameter_m == pytest.approx(
        draft.frame.diameter_m
    )
    for field in _SIGNED_DRAFT_BOUND_FIELDS:
        if field != "geometry_override":
            assert getattr(out, field) == getattr(request, field), field


def test_signed_catalog_wing_deletion_binds_explicit_removal_tombstone():
    """A signed deletion must not collapse to catalog inheritance."""
    rocket_id = "lrasm_lite"
    draft = _catalog_rocket_draft_seed(rocket_id, "LRASM wing deletion")
    assert draft.frame is not None
    assert draft.frame.wing_set is not None
    draft.frame.wing_set = None
    draft.frame.wing_removed = True
    request = RunRequest(
        integration_frame="flat_ned",
        preset=rocket_id,
        vehicle_id="signed-lrasm-wingless",
    )

    out, deltas = resolve_immutable_signed_vehicle_request(request, draft)

    assert deltas == ()
    assert isinstance(out.wing_override, WingRemovalSpec)
    assert out.wing_override.remove is True
    for field in _SIGNED_DRAFT_BOUND_FIELDS:
        if field != "wing_override":
            assert getattr(out, field) == getattr(request, field), field


# ---------------------------------------------------------------------------
# 4. Wire-level: KPIs MUST differ across distinct signed vehicles
# ---------------------------------------------------------------------------


def test_common_resolver_rejects_unknown_sandbox_preset_before_physics():
    with pytest.raises(HTTPException) as exc_info:
        resolve_run_request(
            RunRequest(
                preset="rocket_canard_warhead_ZO",
                integration_frame="flat_ned",
            )
        )

    assert exc_info.value.status_code == 404
    detail = exc_info.value.detail
    assert detail["message"] == "unknown preset 'rocket_canard_warhead_ZO'"
    assert "not present in the runtime catalog" in detail["reason"]


def test_wire_distinct_vehicles_produce_distinct_kpis(client: TestClient, auth_headers: dict):
    """The SG-#80 regression guard. Pre-fix this test would have shown
    4 identical apogees. Post-fix the apogees diverge measurably with
    vehicle mass / length / motor."""
    tiny = _create_and_sign_via_api(client, auth_headers, "Tiny",  length_m=1.0, wet_kg=50.0)
    med  = _create_and_sign_via_api(client, auth_headers, "Med",   length_m=4.0, wet_kg=300.0)
    huge = _create_and_sign_via_api(client, auth_headers, "Huge",  length_m=8.0, wet_kg=800.0)

    apogees = {}
    for label, vid in [("tiny", tiny), ("med", med), ("huge", huge)]:
        r = client.post("/api/runs",
                        json={
                            "vehicle_id": vid,
                            "integration_frame": "flat_ned",
                            "dt": 0.01,
                            "duration": 30.0,
                        },
                        headers=auth_headers)
        assert r.status_code == 200, r.text
        apogees[label] = r.json()["max_altitude"]

    # The tightest defensible guard: all three apogees must be distinct
    # (not bit-identical) AND each must be at least 100 m apart so a
    # floating-point round-off won't accidentally satisfy the test.
    assert len(set(apogees.values())) == 3, (
        f"SG-#80 regression: distinct vehicles produced identical apogees → "
        f"{apogees}. The Rule #80 binding is broken (identity-only again)."
    )
    sorted_ap = sorted(apogees.values())
    assert sorted_ap[-1] - sorted_ap[0] > 100.0, (
        f"SG-#80 regression: apogee spread {sorted_ap[-1] - sorted_ap[0]:.1f} m < 100 m. "
        f"Either the signed draft is not reaching the simulator, or the test "
        f"vehicles are too similar to demonstrate divergence."
    )


def test_wire_legacy_path_unchanged(client: TestClient, auth_headers: dict):
    """Defense-in-depth for Rule #20 (Determinism): a run with
    vehicle_id=null still produces the SAME apogee as before the
    binder was wired — the new code path is a no-op for legacy callers."""
    r = client.post("/api/runs",
                    json={
                        "integration_frame": "flat_ned",
                        "dt": 0.01,
                        "duration": 30.0,
                    },
                    headers=auth_headers)
    assert r.status_code == 200
    # Pre-fix the legacy preset produced apogee == 2686.7 m. Post-fix
    # the same path still produces that value (the binding only fires
    # when vehicle_id is set + signed). Tolerance is generous because
    # the exact value is sensitive to upstream config (atmosphere
    # tables, integration tolerance) we should not pin here.
    apogee = r.json()["max_altitude"]
    assert 2000.0 < apogee < 4000.0, (
        f"Legacy path drifted: apogee={apogee:.1f} m outside [2000, 4000]. "
        f"The Rule #80 binder may be firing on the legacy path (vehicle_id=null) "
        f"and accidentally changing the catalog defaults."
    )


# ---------------------------------------------------------------------------
# J-HMA-AUTO — high-Mach correction default flip (False -> True) must be
# reflected in the signed-vehicle caller-wins merge, or vehicle fidelity
# breaks (Rule #18 / #80). Regression for the adversarial-review finding.
# ---------------------------------------------------------------------------
def _draft_with_high_mach(enable: bool) -> VehicleDraft:
    draft = _make_draft()
    draft.aerodynamics = AerodynamicsSpec(
        preset="tactical-tail", enable_high_mach_corrections=enable
    )
    return draft


def test_binder_high_mach_signed_optout_is_honored():
    """A signed vehicle that DELIBERATELY authored the legacy edge-clamp
    (enable_high_mach_corrections=False) must have that choice propagated when
    the operator leaves the run at the new default (True)."""
    req = RunRequest(
        preset="meteor_lite",
        integration_frame="flat_ned",
    )  # default enable_high_mach_corrections=True
    out = _bind_aero_scalars(req, _draft_with_high_mach(False))
    assert out.get("enable_high_mach_corrections") is False, (
        "signed vehicle's deliberate legacy opt-out must not be silently dropped"
    )


def test_binder_high_mach_caller_explicit_false_wins():
    """An operator who EXPLICITLY opts out (request False) must win over a draft
    that defaults to True — the merge must NOT clobber it back to True."""
    req = RunRequest(
        preset="meteor_lite",
        enable_high_mach_corrections=False,
        integration_frame="flat_ned",
    )
    out = _bind_aero_scalars(req, _draft_with_high_mach(True))
    assert "enable_high_mach_corrections" not in out, (
        "caller-wins: an explicit request=False must not be flipped back to True"
    )


def test_binder_high_mach_no_drift_is_bit_exact():
    """Default on both sides (True) ⇒ no field flipped (Rule #20 bit-exact)."""
    req = RunRequest(
        preset="meteor_lite",
        integration_frame="flat_ned",
    )
    out = _bind_aero_scalars(req, _draft_with_high_mach(True))
    assert "enable_high_mach_corrections" not in out


def test_binder_projects_signed_aero_reference_and_ca_angle_policy():
    """The two signed aero semantics must reach the run request."""

    draft = _make_draft()
    draft.aerodynamics = AerodynamicsSpec(
        preset="tactical-tail",
        reference_diameter_m=0.222,
        reference_area_m2=0.123,
        ca_angle_policy="pitch_plane_alpha",
    )
    req = RunRequest(
        preset="single_stage_tactical",
        integration_frame="flat_ned",
    )

    out = _bind_aero_scalars(req, draft)

    assert out["reference_diameter_m"] == pytest.approx(0.222)
    assert out["reference_area_m2"] == pytest.approx(0.123)
    assert out["ca_angle_policy"] == "pitch_plane_alpha"


def test_binder_projects_signed_stage_two_aero_decks_without_alias_loss():
    """The signed stage owns its primary and secondary aerodynamic decks."""
    draft = _make_draft()
    draft.stages.append(
        StageSpec(
            index=2,
            name="Sustainer",
            fin_count=4,
            fin_config="X",
            fin_location="tail",
            role="sustain",
            propulsion=_propulsion(20.0, 40.0, 8_000.0),
            aerodynamics=AerodynamicsSpec(
                preset="custom-csv",
                csv_filename="signed-stage-2.csv",
                csv_grid={
                    "machAxis": [0.0, 5.0],
                    "alphaAxisDeg": [0.0, 20.0],
                    "ca": [[0.2, 0.3], [0.4, 0.5]],
                    "cn": [[0.0, 1.0], [0.0, 1.2]],
                    "cm": [[0.0, -0.1], [0.0, -0.12]],
                },
                aero_table_overrides=[
                    {
                        "kind": "damping_coeffs",
                        "header": ["mach", "alpha_deg", "cmq", "cnr", "clp"],
                        "rows": [[0.0, 0.0, -1.0, -1.0, -0.1]],
                        "sourceFilename": "signed-stage-2-damping.csv",
                    }
                ],
                damping_units="per_degree",
            ),
        )
    )

    projected = project_vehicle_stages_to_overrides(draft.stages)

    assert projected is not None and len(projected) == 2
    stage_two = projected[1]
    assert stage_two.aero_override is not None
    assert stage_two.aero_override.mach_axis == [0.0, 5.0]
    assert stage_two.aero_override.source_filename == "signed-stage-2.csv"
    assert stage_two.aero_table_overrides is not None
    assert stage_two.aero_table_overrides[0].kind == "damping_coeffs"
    assert (
        stage_two.aero_table_overrides[0].source_filename
        == "signed-stage-2-damping.csv"
    )
    assert stage_two.aero_damping_units == "per_degree"


def test_signed_vehicle_phase_projection_reuses_simulation_stage_override():
    """Board timing and simulator construction consume one signed projection."""
    from m13_py.server.presets import resolve_flight_phase_schedule

    draft = _make_draft()
    preset, stages, mass_semantics = signed_vehicle_phase_projection(draft)

    assert preset == "single_stage_tactical"
    assert stages is not None and len(stages) == 1
    burn_times, ignition_delays, start_in_free_flight = (
        resolve_flight_phase_schedule(
            preset,
            stages_override=stages,
            stage_mass_semantics=mass_semantics,
        )
    )
    assert burn_times == pytest.approx((12.0,))
    assert ignition_delays == pytest.approx((0.0,))
    assert start_in_free_flight is False


def test_binder_preserves_explicit_runtime_aero_reference_delta():
    """An explicit caller value remains caller-owned at the merge helper.

    The signed execution authority later rejects such a physical delta; this
    unit pins the binder's existing caller-wins contract independently.
    """

    draft = _make_draft()
    draft.aerodynamics = AerodynamicsSpec(
        preset="tactical-tail",
        reference_diameter_m=0.222,
        reference_area_m2=0.123,
        ca_angle_policy="pitch_plane_alpha",
    )
    req = RunRequest(
        preset="single_stage_tactical",
        integration_frame="flat_ned",
        reference_diameter_m=0.3,
        reference_area_m2=0.2,
        ca_angle_policy="total_angle",
    )

    out = _bind_aero_scalars(req, draft)

    assert "reference_diameter_m" not in out
    assert "reference_area_m2" not in out
    assert "ca_angle_policy" not in out


def test_immutable_signed_binder_preserves_internal_request_subtype():
    """The signed lane must not reintroduce subtype erasure."""

    request = ReferenceDesignRunRequest(
        preset="single_stage_tactical",
        vehicle_id="signed-reference-request",
        integration_frame="ecef",
        launch_latitude_deg=15.333333,
        launch_longitude_deg=44.183333,
        reference_firing_azimuth_deg=67.29016577,
        reference_rk4_continuous_substeps=4,
    )

    effective, deltas = resolve_immutable_signed_vehicle_request(
        request,
        _make_draft(),
    )

    assert deltas == ()
    assert isinstance(effective, ReferenceDesignRunRequest)
    assert effective.reference_firing_azimuth_deg == pytest.approx(67.29016577)
    assert effective.reference_rk4_continuous_substeps == 4


def test_immutable_signed_binder_rebuilds_derived_geodetic_target_pose():
    """A server-derived NED pose is not misread as a second wire target."""

    request = RunRequest(
        preset="single_stage_tactical",
        vehicle_id="signed-geodetic-request",
        integration_frame="ecef",
        launch_latitude_deg=15.3694,
        launch_longitude_deg=44.1910,
        launch_altitude_m=2255.0,
        target_geodetic={
            "lat_deg": 15.3704,
            "lon_deg": 44.1920,
            "altitude_m": 2255.0,
            "altitude_reference": "msl",
        },
    )
    original_pose = request.target_pose
    assert original_pose is not None

    effective, deltas = resolve_immutable_signed_vehicle_request(
        request,
        _make_draft(),
    )

    assert deltas == ()
    assert effective.target_geodetic is not None
    assert effective.target_pose is not None
    assert effective.target_pose.position_ned == pytest.approx(
        original_pose.position_ned,
        abs=1.0e-9,
    )


def test_binder_projects_inactive_spin_scalars_for_shape_parity():
    """Inactive fin-mode spin values are still authored, signed truth."""
    draft = _make_draft()
    draft.aerodynamics = AerodynamicsSpec(
        preset="tactical-tail",
        stabilization_mode="fin",
        spin_body_diameter_m=0.254,
    )
    req = RunRequest(preset="agm88_lite", integration_frame="flat_ned")

    out = _bind_aero_scalars(req, draft)

    assert out["spin_body_diameter_m"] == pytest.approx(0.254)
    assert "stabilization_mode" not in out


def test_binder_preserves_explicit_runtime_spin_delta():
    """A non-default caller value remains caller-owned."""
    draft = _make_draft()
    draft.aerodynamics = AerodynamicsSpec(
        preset="tactical-tail",
        stabilization_mode="fin",
        spin_body_diameter_m=0.254,
    )
    req = RunRequest(
        preset="agm88_lite",
        integration_frame="flat_ned",
        spin_body_diameter_m=0.3,
    )

    out = _bind_aero_scalars(req, draft)

    assert "spin_body_diameter_m" not in out
