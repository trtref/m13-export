# SPDX-License-Identifier: Apache-2.0
"""
Signed-vehicle → RunRequest binding (Rule #80 data layer).

The Layer-1 closure of the Rule #80 (Run-Source Vehicle Provenance)
identity gap discovered in the post-J-R7.RULE80.1 verification.

Pre-fix snapshot of the bug (verified empirically 2026-06-04 via
`/tmp/jihad-audit-2026-06-04/verify_rule80_data_layer.py`):

    Run                          snap.vid           apogee     time      maxQ
    ---------------------------- -------------- ---------- ------- ----------
    legacy (vehicle_id=null)     null               2686.7    30.0      34013
    Tiny  signed (1m,  50kg)     9c955329...        2686.7    30.0      34013
    Med   signed (4m,  300kg)    bf023020...        2686.7    30.0      34013
    Huge  signed (8m,  800kg)    448271c1...        2686.7    30.0      34013

4 vehicles spanning 16× in mass and 8× in length produced
bit-identical KPIs — the Rule #80 implementation merely validated +
echoed the id; it never pushed the signed draft into the simulator
build path. The snapshot truthfully named the vehicle, but the run
used the catalog default (Qabthah1) regardless. F30 (Rule #36
fabricated output) on the cross-layer boundary the Rule #80 founding
documentation claimed to close.

Post-fix contract (this module): when ``RunRequest.vehicle_id`` is
set + signed, ``apply_signed_vehicle_to_request`` rebuilds the
request so the simulator factory sees the signed draft's geometry +
mass + stages + payload + wing + (catalog) preset *before* it walks
its 3-tier aero fallback. Override fields the caller explicitly
supplied are PRESERVED verbatim (caller-wins for sandbox tuning —
the operator-tweaked configuration on top of the signed base). Only
omitted overrides get filled from the signed draft.

Why a separate helper instead of inlining in ``app.py::run_sim``:

  * Rule #23 (reusability) — the same conversion is used by /api/runs
    (REST), the WS ``streamTelemetry`` start frame (J-R7.RULE80.3
    follow-up), and ``/api/runs/montecarlo`` (J-R7.RULE80.3).
  * Rule #29 (test priority) + Rule #59 (test-the-tester) — a pure
    value-mapper isolates the binding logic from the I/O concerns of
    the endpoint (auth, audit, simulator construction) so unit tests
    can pin every (request_field × draft_field) precedence pair
    without spinning up the runtime.
  * Rule #15 (root-cause) — the bug is structural (one missing
    step in the pipeline); the fix has to be reachable from every
    caller of the run path, not just /api/runs.

@req SR-DSN-RUN-VEHICLE-IDENTITY-001 Rule #80 Rule #15 Rule #23
     Rule #36 Rule #67
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import List, Optional, Sequence, Union

# vehicles + schemas live in the same package; the imports stay
# stable because both ship from py_glue.m13_py.server.
from .vehicles import VehicleDraft, StageSpec
from .schemas import (
    AeroOverrideSpec,
    AeroTableOverrideSpec,
    RunRequest,
    GeometryOverride,
    MassOverride,
    StageOverrideSpec,
    VehicleMassPropertiesSpec,
    VehicleThermalSpec,
    WingRemovalSpec,
    WingSetSpec,
    _MassAnchorOverride,
)


# ---------------------------------------------------------------------------
# Per-section binders. Each one returns the EFFECTIVE override field —
# the original (caller-wins) if non-None, otherwise the value derived
# from the signed draft (None if the draft didn't author it either).
# Pure functions, no I/O, fully testable in isolation.
# ---------------------------------------------------------------------------


def _persisted_aero_override(aero) -> Optional[AeroOverrideSpec]:
    """Convert the camelCase persistence grid into the strict run model."""
    if aero is None or aero.csv_grid is None:
        return None
    raw = (
        aero.csv_grid.model_dump(by_alias=False)
        if hasattr(aero.csv_grid, "model_dump")
        else dict(aero.csv_grid)
    )

    def _value(snake: str, camel: str):
        return raw[snake] if snake in raw else raw.get(camel)

    return AeroOverrideSpec.model_validate(
        {
            "mach_axis": _value("mach_axis", "machAxis"),
            "alpha_axis_deg": _value("alpha_axis_deg", "alphaAxisDeg"),
            "ca": raw.get("ca"),
            "cn": raw.get("cn"),
            "cm": raw.get("cm"),
            "source_filename": aero.csv_filename,
        }
    )


def _persisted_aero_tables(aero) -> Optional[List[AeroTableOverrideSpec]]:
    """Project persisted per-stage tables without losing source filenames."""
    if aero is None or not aero.aero_table_overrides:
        return None
    projected: List[AeroTableOverrideSpec] = []
    for table in aero.aero_table_overrides:
        raw = (
            table.model_dump(by_alias=False)
            if hasattr(table, "model_dump")
            else dict(table)
        )
        projected.append(
            AeroTableOverrideSpec.model_validate(
                {
                    "kind": raw.get("kind"),
                    "header": raw.get("header"),
                    "rows": raw.get("rows"),
                    "source_filename": raw.get(
                        "source_filename", raw.get("sourceFilename")
                    ),
                }
            )
        )
    return projected


def _bind_geometry(
    request_value: Optional[GeometryOverride],
    draft: VehicleDraft,
) -> Optional[GeometryOverride]:
    """``frame.{length_m, diameter_m, wall_thickness_mm}`` → GeometryOverride.

    Caller-wins: when the request already carried a geometry override,
    the operator deliberately tweaked the signed base — leave it.
    Otherwise materialise the signed frame so the simulator's L_ref +
    D_body match the operator-approved configuration.
    """
    if request_value is not None:
        return request_value
    if draft.frame is None:
        return None
    return GeometryOverride(
        length_m=draft.frame.length_m,
        diameter_m=draft.frame.diameter_m,
        wall_thickness_mm=draft.frame.wall_thickness_mm,
    )


def _bind_wing(
    request_value: Optional[Union[WingSetSpec, WingRemovalSpec]],
    draft: VehicleDraft,
) -> Optional[Union[WingSetSpec, WingRemovalSpec]]:
    """Map the signed frame's three-state wing contract onto the run wire.

    Geometry replaces the catalog wing, ``WingRemovalSpec`` removes it, and
    None inherits it.  The explicit tombstone is essential: returning None for
    an authored deletion would silently resurrect the catalog wing.
    """
    if request_value is not None:
        return request_value
    if draft.frame is None:
        return None
    if draft.frame.wing_removed is True:
        return WingRemovalSpec(remove=True)
    if draft.frame.wing_set is None:
        return None
    return WingSetSpec(**draft.frame.wing_set.model_dump(by_alias=False))


def _bind_mass(
    request_value: Optional[MassOverride],
    draft: VehicleDraft,
) -> Optional[MassOverride]:
    """``mass_properties.{wet,dry}`` → MassOverride.

    Single-stage drafts carry the mass at the rocket level; multi-stage
    drafts carry it per stage (handled in ``_bind_stages``). The
    multi-stage gate here mirrors the wizard's
    ``vehicle.draft.stages.length < 2`` guard in useSimStore so the
    per-stage source-of-truth (F-STAGE-1 / J-R-MASS-1 policy) wins.
    """
    if request_value is not None:
        return request_value
    if draft.mass_properties is None:
        return None
    # Multi-stage: per-stage mass is the source of truth (Rule #41
    # quantity-handoff). Leave rocket-level mass_override at None so the
    # backend `collect_mass_override_multistage_warnings` path stays
    # consistent with the wizard's pre-existing gate.
    if len(draft.stages) >= 2:
        return None
    mp = draft.mass_properties
    return MassOverride(
        wet=_MassAnchorOverride(
            mass_kg=mp.wet.mass_kg,
            cg_x_m=mp.wet.cg_x_m,
            inertia_kgm2=mp.wet.inertia_kgm2,
        ),
        dry=_MassAnchorOverride(
            mass_kg=mp.dry.mass_kg,
            cg_x_m=mp.dry.cg_x_m,
            inertia_kgm2=mp.dry.inertia_kgm2,
        ),
    )


def _stage_to_override(stage: StageSpec) -> Optional[StageOverrideSpec]:
    """``VehicleDraft.stages[i]`` → ``RunRequest.stages_override[i]``.

    The TS wizard mirrors this transformation in the store-free
    ``buildStagesOverride`` composer (`web/src/composers/buildStagesOverride.ts`,
    `_extractStageOverride`). This is the server twin of that helper so
    the backend binding (vehicle_id set + caller omitted stages_override)
    produces the SAME projection the wizard produces (Rule #23 / #99 /
    #101 convergence).

    Returns ``None`` — telling ``_bind_stages`` to fall back to the
    catalog stage layout — when the stage is not fully authored, exactly
    mirroring the client's `_extractStageOverride`:

      * ``propulsion is None``  (unauthored / coast-only upper stage), or
      * ``dry_mass_kg <= 0``    (would trip StageOverrideSpec's gt=0), or
      * ``propellant_mass_kg < 0``.

    J-GNC-STAGES-OVERRIDE-EXTRACT (2026-07-11) — pre-fix this function
    returned a ``StageOverrideSpec`` unconditionally and crashed the run
    path (HTTP 500) two ways: (1) it set ``mass_dry_kg=0.0`` for
    propulsion-less stages, violating the field's ``gt=0`` validator; and
    (2) it forwarded ``stage.mass_properties`` / ``stage.thermal``
    (vehicles.py ``MassPropertiesSpec`` / ``ThermalSpec``) straight into
    ``StageOverrideSpec.mass_properties`` / ``.thermal`` which expect the
    schemas.py ``VehicleMassPropertiesSpec`` / ``VehicleThermalSpec``
    (Rule #14 cross-model shape mismatch). Both are fixed below: the
    partial-authoring case bails to None (catalog fallback), and the two
    cross-model blobs are coerced via ``model_dump(by_alias=False)`` →
    ``model_validate`` (snake_case round-trip; field names are identical
    across the two models).
    """
    propulsion = stage.propulsion  # StagePreviewInput | None

    # Partial authoring → catalog fallback (mirrors the client's
    # `_extractStageOverride` null-bail so both request builders agree on
    # which drafts get an override vs. defer to `preset.stages`).
    if propulsion is None:
        return None

    mass_dry_kg = propulsion.dry_mass_kg
    mass_propellant_kg = propulsion.propellant_mass_kg
    if mass_dry_kg <= 0.0 or mass_propellant_kg < 0.0:
        return None

    # burn_time + thrust + isp live inside the kind-specific sub-spec.
    if propulsion.solid is not None:
        burn_time_s = propulsion.solid.burn_time_s
        nominal_thrust_n = propulsion.solid.nominal_thrust_N
        isp_s = propulsion.solid.isp_s
    elif propulsion.liquid is not None:
        isp_s = propulsion.liquid.isp_vac_s
        nominal_thrust_n = (
            propulsion.liquid.nominal_thrust_vac_N
            * propulsion.liquid.throttle
        )
        mass_flow_kg_s = nominal_thrust_n / (isp_s * 9.80665)
        burn_time_s = mass_propellant_kg / mass_flow_kg_s
    elif propulsion.hybrid is not None:
        hybrid = propulsion.hybrid
        isp_s = hybrid.isp_vac_design_s
        burn_area_m2 = (
            2.0
            * math.pi
            * hybrid.initial_port_radius_m
            * hybrid.grain_length_m
        )
        oxidizer_flux_kg_m2_s = hybrid.max_ox_flow_kg_s / (
            math.pi * hybrid.initial_port_radius_m**2 + 1.0e-9
        )
        regression_rate_m_s = (
            hybrid.regression_a_m_s
            * oxidizer_flux_kg_m2_s**hybrid.regression_n
        )
        fuel_flow_kg_s = 920.0 * burn_area_m2 * regression_rate_m_s
        mass_flow_kg_s = max(
            fuel_flow_kg_s * (1.0 + hybrid.of_design), 1.0e-3
        )
        nominal_thrust_n = mass_flow_kg_s * isp_s * 9.80665
        burn_time_s = mass_propellant_kg / mass_flow_kg_s
    else:
        # Air-breathing (turbofan/turbojet/ramjet/scramjet) or table —
        # no burn-time scalar applies; the StageOverrideSpec validator +
        # the catalog fallback handle it.
        burn_time_s = 0.0
        nominal_thrust_n = None
        isp_s = None

    # Coerce the two cross-model authoring blobs (vehicles.py models →
    # schemas.py models). Field names are identical; the alias round-trip
    # normalises to snake_case so the StrictModel/BaseModel validation on
    # the schemas.py side accepts them.
    mass_properties = (
        VehicleMassPropertiesSpec.model_validate(
            stage.mass_properties.model_dump(by_alias=False)
        )
        if stage.mass_properties is not None
        else None
    )
    thermal = (
        VehicleThermalSpec.model_validate(
            stage.thermal.model_dump(by_alias=False)
        )
        if stage.thermal is not None
        else None
    )

    return StageOverrideSpec(
        name=stage.name,
        mass_dry_kg=mass_dry_kg,
        mass_propellant_kg=mass_propellant_kg,
        burn_time_s=burn_time_s,
        nominal_thrust_n=nominal_thrust_n,
        isp_s=isp_s,
        # VehicleDraft owns nozzle authoring inside the kind-specific
        # propulsion block. StageOverrideSpec is the runtime projection and
        # presets._apply_stage_overrides consumes these flattened fields.
        # Keep the server projection byte/field-equivalent to the TypeScript
        # buildStagesOverride composer so a no-edit catalog fork is not
        # mistaken for an operator-authored stage replacement.
        nozzle_exit_area_m2=(
            propulsion.solid.nozzle_exit_area_m2
            if propulsion.solid is not None
            else None
        ),
        nozzle_exit_pressure_pa=(
            propulsion.solid.nozzle_exit_pressure_pa
            if propulsion.solid is not None
            else None
        ),
        nozzle_exit_station_from_nose_m=(
            propulsion.solid.nozzle_exit_station_from_nose_m
            if propulsion.solid is not None
            else None
        ),
        # Vehicle owns the physical stage only. The selected signed GNC
        # projection overlays gnc_separation_logic and ignition_delay_s.
        separation_trigger="Burnout",
        gnc_separation_logic=None,
        length_m=stage.length_m,
        fin_location=stage.fin_location,
        fin_count=stage.fin_count,
        fin_config=stage.fin_config,
        canard_geom=stage.canard_geom,
        role=stage.role,
        separation_mode=stage.separation_mode,
        ignition_delay_s=None,
        mass_properties=mass_properties,
        propulsion_spec=stage.propulsion,
        thermal=thermal,
        aero_preset=(
            stage.aerodynamics.preset
            if stage.aerodynamics is not None
            else None
        ),
        reference_diameter_m=(
            stage.aerodynamics.reference_diameter_m
            if stage.aerodynamics is not None
            else None
        ),
        reference_area_m2=(
            stage.aerodynamics.reference_area_m2
            if stage.aerodynamics is not None
            else None
        ),
        sideslip_angle_policy=(
            stage.aerodynamics.sideslip_angle_policy
            if stage.aerodynamics is not None
            else None
        ),
        ca_angle_policy=(
            stage.aerodynamics.ca_angle_policy
            if stage.aerodynamics is not None
            else None
        ),
        aero_override=_persisted_aero_override(stage.aerodynamics),
        aero_table_overrides=_persisted_aero_tables(stage.aerodynamics),
        aero_damping_units=(
            stage.aerodynamics.damping_units
            if (
                stage.aerodynamics is not None
                and stage.aerodynamics.aero_table_overrides
                and any(
                    (
                        table.get("kind")
                        if isinstance(table, dict)
                        else getattr(table, "kind", None)
                    )
                    == "damping_coeffs"
                    for table in stage.aerodynamics.aero_table_overrides
                )
            )
            else None
        ),
        ca_multiplier=(
            stage.aerodynamics.ca_multiplier
            if stage.aerodynamics is not None
            else None
        ),
    )


def project_vehicle_stages_to_overrides(
    stages: Sequence[StageSpec],
) -> Optional[List[StageOverrideSpec]]:
    """Project one authored vehicle stack through the canonical stage mapper.

    This function owns the stack-level ``all-or-catalog`` policy in addition
    to the per-stage propulsion projection performed by
    :func:`_stage_to_override`.  Every server-side caller that starts from
    ``VehicleDraft.stages`` must use this function; otherwise coast stages,
    liquid/hybrid derivations, mass-anchor coercion, and partial-authoring
    fallback can drift between run, verify, mission, and GNC-reference paths.

    A typed coast stage (``propulsion.kind == 'coast'``) is fully authored and
    therefore projects to ``burn_time_s == 0.0``.  A stage with no propulsion
    object is partial authoring and causes the whole stack to fall back to the
    catalog, matching the frontend ``buildStagesOverride`` contract.
    """
    if not stages:
        return None

    overrides: List[StageOverrideSpec] = []
    for stage in stages:
        override = _stage_to_override(stage)
        if override is None:
            return None
        overrides.append(override)
    return overrides


def _bind_stages(
    request_value: Optional[List[StageOverrideSpec]],
    draft: VehicleDraft,
) -> Optional[List[StageOverrideSpec]]:
    """``stages[]`` → List[StageOverrideSpec].

    Caller-wins. Otherwise projects the signed draft's stages through
    ``_stage_to_override``. If ANY stage is only partially authored
    (``_stage_to_override`` returns None), the whole override bails to
    None so the resolved preset's catalog stage layout survives intact —
    mirroring the client `buildStagesOverride`'s "all-or-catalog" gate
    (Rule #23 / #99 / #101). This is what prevents the pre-fix 500: a
    multi-stage draft with an unpowered upper stage no longer forces a
    ``mass_dry_kg=0`` StageOverrideSpec through the validator.
    """
    if request_value is not None:
        return request_value
    return project_vehicle_stages_to_overrides(draft.stages)


def _bind_aero_override(
    request_value,  # Optional[AeroOverrideSpec]
    draft: VehicleDraft,
):  # -> Optional[AeroOverrideSpec]
    """``aerodynamics.csv_grid`` → ``RunRequest.aero_override``.

    The wizard authors aero on Page 1.7 via CSV upload; the parsed
    grid lands in ``VehicleDraft.aerodynamics.csv_grid`` (Dict[str,
    Any] with mach_axis/alpha_axis_deg/ca/cn/cm). The schema mirrors
    ``AeroOverrideSpec`` 1:1, so the binding is just a model_validate
    call.

    Why this exists: F30 (Rule #36) fabricated-output cross-layer bug
    discovered alongside Rule #80 — when the operator authored a
    custom aero CSV at sign time, the unsigned-draft sandbox run
    consumed it (via useSimStore wiring), but a re-opened tab firing
    /api/runs with vehicle_id-only would skip it. Closing this binding
    means the signed vehicle's aero authoring survives every legal
    entry point to the run.
    """
    if request_value is not None:
        return request_value
    return _persisted_aero_override(draft.aerodynamics)


def _bind_aero_scalars(
    request: RunRequest,
    draft: VehicleDraft,
) -> dict:
    """``aerodynamics.{reference_diameter_m, reference_area_m2,
    ca_angle_policy, ca_multiplier,
    enable_high_mach_corrections, high_mach_cone_half_angle_deg,
    stabilization_mode,
    initial_spin_rate_rad_s, spin_body_diameter_m,
    spin_magnus_coefficient, spin_rolling_damping_coefficient}``.

    Each scalar follows the same caller-wins rule: if the request
    carries a non-default value the operator overrode in this run,
    keep it; otherwise materialise from the signed draft.

    The defaults here MUST match the RunRequest field defaults so we
    only flip a field when the draft truly authored a non-default
    value (Rule #20 bit-exact preservation for legacy callers).
    """
    out = {}
    aero = draft.aerodynamics
    if aero is None:
        return out

    # Project every authored scalar independently. Grouping spin parameters
    # behind ``stabilization_mode != 'fin'`` made an inactive-but-visible
    # catalog value (for example AGM-88 spin_body_diameter_m=0.254) disappear
    # from the server projection while the UI correctly materialised it. The
    # catalog-fork comparer then classified that shape-only difference as a
    # runtime edit. Per-field default-aware binding preserves caller-wins and
    # gives the signed and catalog projections the same semantic shape.
    fields = (
        "reference_diameter_m",
        "reference_area_m2",
        "ca_angle_policy",
        "ca_multiplier",
        "sideslip_angle_policy",
        "enable_high_mach_corrections",
        "high_mach_cone_half_angle_deg",
        "stabilization_mode",
        "initial_spin_rate_rad_s",
        "spin_body_diameter_m",
        "spin_magnus_coefficient",
        "spin_rolling_damping_coefficient",
    )
    for field in fields:
        default = RunRequest.model_fields[field].get_default(
            call_default_factory=True
        )
        request_value = getattr(request, field)
        authored_value = getattr(aero, field)
        if request_value == default and authored_value != default:
            out[field] = authored_value

    return out


def _bind_aero_tables(
    request: RunRequest,
    draft: VehicleDraft,
) -> dict:
    """Project signed secondary aero tables and their unit basis.

    These fields are physically active in ``presets.py`` and therefore cannot
    remain frontend-only when a run supplies only ``vehicle_id``.  The table
    list is validated against the strict run-wire model here; malformed signed
    persistence fails before simulator construction instead of silently
    falling back to catalog data.
    """

    aero = draft.aerodynamics
    if aero is None:
        return {}

    out: dict = {}
    projected_tables = _persisted_aero_tables(aero)
    if request.aero_table_overrides is None and projected_tables:
        out["aero_table_overrides"] = projected_tables
    if (
        request.aero_damping_units is None
        and aero.aero_table_overrides
        and any(
            isinstance(table, dict)
            and table.get("kind") == "damping_coeffs"
            for table in aero.aero_table_overrides
        )
    ):
        out["aero_damping_units"] = aero.damping_units
    return out


def _bind_thermal_scalars(
    request: RunRequest,
    draft: VehicleDraft,
) -> dict:
    """``thermal.{enable_ablation, ablation_material, tps_thickness_mm,
    nose_radius_m}``."""
    out = {}
    th = draft.thermal
    if th is None:
        return out

    if not request.enable_ablation and th.enable_ablation:
        out["enable_ablation"] = True
        out["ablation_material"] = th.ablation_material
        out["tps_thickness_mm"] = th.tps_thickness_mm
        out["nose_radius_m"] = th.nose_radius_m

    return out


def _bind_preset(
    request_preset: str,
    draft: VehicleDraft,
) -> str:
    """Resolve the effective ``preset`` for the signed draft.

    Logic:
      * If the caller explicitly chose a preset other than the default
        ``'single_stage_tactical'``, respect it (operator deliberately
        picked a different aero baseline at run time).
      * Else if the signed draft has ``clone_source`` set, use it —
        the signed vehicle was authored as a clone of a catalog rocket
        and the catalog's aero CSV is the matching baseline for the
        signed geometry.
      * Else keep the default — the signed vehicle was authored from
        scratch; the run will use the default catalog preset + the
        synthetic aero fall-back. This is the wider Rule #18 / aero-
        coupling gap (J-R7.RULE80.0.5 follow-up); pinning the binding
        contract here keeps the legacy path bit-exact.
    """
    if request_preset != "single_stage_tactical":
        return request_preset
    return signed_vehicle_runtime_preset(draft)


def signed_vehicle_runtime_preset(draft: VehicleDraft) -> str:
    """Catalog baseline that must be captured and replayed for a signed draft."""

    if draft.clone_source:
        return draft.clone_source
    lineage = draft.physics_lineage
    if (
        lineage is not None
        and lineage.kind == "family-default"
        and lineage.representative_id
    ):
        return lineage.representative_id
    return "single_stage_tactical"


def signed_vehicle_phase_projection(
    draft: VehicleDraft,
    *,
    catalog_root_override: Optional[Path] = None,
) -> tuple[str, Optional[List[StageOverrideSpec]], str]:
    """Resolve the exact stage authority used by a signed-vehicle run.

    Catalog clones are copy-on-write: an unchanged stage stack stays on the
    catalog-native path, while a physical stage or mass-semantics difference
    becomes an override. The params writer uses this same projection so its
    board phase schedule cannot diverge from simulation merely because a
    catalog fork materialised display fields.
    """
    preset_name = signed_vehicle_runtime_preset(draft)
    baseline = _catalog_baseline_for_signed_draft(
        draft,
        catalog_root_override=catalog_root_override,
    )
    signed_semantics = draft.stage_mass_semantics or "component_stack"
    signed_stages = project_vehicle_stages_to_overrides(draft.stages)
    if baseline is None:
        return preset_name, signed_stages, signed_semantics

    baseline_semantics = (
        baseline.stage_mass_semantics or "component_stack"
    )
    baseline_stages = project_vehicle_stages_to_overrides(baseline.stages)
    if (
        signed_stages == baseline_stages
        and signed_semantics == baseline_semantics
    ):
        return preset_name, None, baseline_semantics
    return preset_name, signed_stages, signed_semantics


# ---------------------------------------------------------------------------
# Top-level binder
# ---------------------------------------------------------------------------


# Every RunRequest channel whose value may be materialised from a signed
# VehicleDraft.  Catalog forks use this complete set for a differential
# projection below.  Keeping it beside the binder (rather than in app.py)
# makes adding a new signed-vehicle channel fail visibly in the Rule #117
# tests.
_SIGNED_DRAFT_BOUND_FIELDS = (
    "geometry_override",
    "wing_override",
    "mass_override",
    "stages_override",
    "stage_mass_semantics",
    "aero_override",
    "aero_table_overrides",
    "aero_damping_units",
    "reference_diameter_m",
    "reference_area_m2",
    "ca_angle_policy",
    "ca_multiplier",
    "sideslip_angle_policy",
    "enable_high_mach_corrections",
    "high_mach_cone_half_angle_deg",
    "stabilization_mode",
    "initial_spin_rate_rad_s",
    "spin_body_diameter_m",
    "spin_magnus_coefficient",
    "spin_rolling_damping_coefficient",
    "enable_ablation",
    "ablation_material",
    "tps_thickness_mm",
    "nose_radius_m",
    "vehicle_family",
    "vehicle_mission_class",
)

# A signed vehicle's propulsion is projected through ``stages_override``.
# A separate request-side propulsion override would create a second physical
# authority and is therefore forbidden on the signed lane.
SIGNED_VEHICLE_FORBIDDEN_OVERRIDE_FIELDS = ("propulsion_override",)


def _apply_draft_to_request(
    request: RunRequest,
    draft: VehicleDraft,
) -> RunRequest:
    """Legacy full signed-draft projection used for scratch vehicles.

    Catalog clones are filtered by :func:`apply_signed_vehicle_to_request`
    after this projection so only physical differences from their catalog
    baseline survive.
    """

    update: dict = {
        "preset": _bind_preset(request.preset, draft),
        "geometry_override": _bind_geometry(request.geometry_override, draft),
        "wing_override": _bind_wing(request.wing_override, draft),
        "mass_override": _bind_mass(request.mass_override, draft),
        "stages_override": _bind_stages(request.stages_override, draft),
        "stage_mass_semantics": (
            draft.stage_mass_semantics or "component_stack"
        ),
        "aero_override": _bind_aero_override(request.aero_override, draft),
        "vehicle_family": draft.family,
        "vehicle_mission_class": draft.mission_class,
    }
    update.update(_bind_aero_scalars(request, draft))
    update.update(_bind_aero_tables(request, draft))
    update.update(_bind_thermal_scalars(request, draft))
    return request.model_copy(update=update)


def _catalog_baseline_for_signed_draft(
    draft: VehicleDraft,
    *,
    catalog_root_override: Optional[Path] = None,
) -> Optional[VehicleDraft]:
    """Return the typed catalog seed for a clone, or ``None`` for scratch.

    Both sides pass through the same Pydantic models, so optional-field default
    expansion cannot turn an inherited value into a false operator edit.
    """

    if not draft.clone_source:
        return None
    from .vehicles import _catalog_rocket_draft_seed

    return _catalog_rocket_draft_seed(
        draft.clone_source,
        draft.name or draft.clone_source,
        catalog_root_override=catalog_root_override,
    )


def apply_signed_vehicle_to_request(
    request: RunRequest,
    signed_draft: VehicleDraft,
    *,
    catalog_root_override: Optional[Path] = None,
) -> RunRequest:
    """Rebuild ``request`` so the simulator factory sees the signed draft.

    Precondition: ``signed_draft`` is the ``.draft`` of a
    ``VehicleRecord`` whose ``signed_at`` is not None. Validating that
    signature lives in ``app.py::run_sim`` (Rule #80 422 path).

    Postcondition: scratch vehicles materialise every signed field. Catalog
    clones are copy-on-write: only fields physically different from the typed
    catalog baseline are materialised. A request-side runtime override that is
    different from both the neutral value and the signed value still wins.

    The returned object is a NEW ``RunRequest`` (Pydantic
    ``model_copy(update=...)`` semantics — the input is not mutated).
    """
    catalog_baseline = _catalog_baseline_for_signed_draft(
        signed_draft,
        catalog_root_override=catalog_root_override,
    )
    if catalog_baseline is None:
        return _apply_draft_to_request(request, signed_draft)

    # Pre-contract stored drafts may omit the field to preserve their frozen
    # v1 hash. Resolve those records from the typed, sign-time catalog seed;
    # never infer semantics from the number of records.
    effective_signed_draft = signed_draft
    if signed_draft.stage_mass_semantics is None:
        effective_signed_draft = signed_draft.model_copy(
            update={
                "stage_mass_semantics": (
                    catalog_baseline.stage_mass_semantics
                    or "component_stack"
                )
            }
        )

    # Read declared field defaults without constructing a standalone
    # RunRequest. The system default is round-earth ECEF and therefore a fresh
    # validated request correctly requires a launch latitude/longitude; field
    # default extraction must not fabricate those unrelated mission inputs.
    field_defaults = {
        field: RunRequest.model_fields[field].get_default(
            call_default_factory=True
        )
        for field in _SIGNED_DRAFT_BOUND_FIELDS
    }
    neutral = request.model_copy(
        update=field_defaults
    )
    signed_projection = _apply_draft_to_request(neutral, effective_signed_draft)
    catalog_projection = _apply_draft_to_request(neutral, catalog_baseline)

    update: dict = {
        "preset": _bind_preset(request.preset, effective_signed_draft)
    }
    for field in _SIGNED_DRAFT_BOUND_FIELDS:
        neutral_value = getattr(neutral, field)
        caller_value = getattr(request, field)
        signed_value = getattr(signed_projection, field)
        catalog_value = getattr(catalog_projection, field)

        caller_is_materialised_signed_value = caller_value == signed_value
        caller_is_neutral = caller_value == neutral_value
        caller_is_runtime_delta = (
            not caller_is_neutral
            and not caller_is_materialised_signed_value
        )
        if caller_is_runtime_delta:
            update[field] = caller_value
        elif signed_value != catalog_value:
            update[field] = signed_value
        else:
            # Untouched catalog physics: do not re-materialise it as an
            # override. The preset remains the single source of truth.
            update[field] = neutral_value

    # ``stages_override`` and its interpretation are one atomic physical
    # command. A catalog clone may change stage masses while retaining the
    # catalog's semantics; independent differential filtering must not keep
    # the former and reset the latter to the request default.
    if update.get("stages_override") is not None:
        update["stage_mass_semantics"] = (
            effective_signed_draft.stage_mass_semantics or "component_stack"
        )

    return request.model_copy(update=update)


def resolve_immutable_signed_vehicle_request(
    request: RunRequest,
    signed_draft: VehicleDraft,
    *,
    catalog_root_override: Optional[Path] = None,
) -> tuple[RunRequest, tuple[str, ...]]:
    """Return the server-owned signed projection and any caller deltas.

    The former caller-wins contract made a response look ``signed`` even when
    request-side mass, geometry, propulsion, or aero values replaced the
    approved configuration.  The signed execution lane is now immutable:

    * neutral/omitted values are accepted;
    * values exactly equal to the signed draft are accepted for compatibility
      with older UI clients that materialised the whole draft;
    * every other physical value is reported as a runtime delta and must be
      rejected by the request-resolution boundary.

    The returned request is built from a neutral copy, never from caller
    physical fields, so accepted compatibility values cannot become a second
    source of truth.
    """

    defaults = {
        field: RunRequest.model_fields[field].get_default(
            call_default_factory=True
        )
        for field in _SIGNED_DRAFT_BOUND_FIELDS
    }
    default_preset = RunRequest.model_fields["preset"].get_default(
        call_default_factory=True
    )
    neutral = request.model_copy(
        update={**defaults, "preset": default_preset}
    )
    materialised_signed = _apply_draft_to_request(neutral, signed_draft)
    effective = apply_signed_vehicle_to_request(
        neutral,
        signed_draft,
        catalog_root_override=catalog_root_override,
    )

    deltas: list[str] = []
    for field in _SIGNED_DRAFT_BOUND_FIELDS:
        caller_value = getattr(request, field)
        accepted_values = (
            getattr(neutral, field),
            getattr(materialised_signed, field),
            getattr(effective, field),
        )
        if not any(caller_value == accepted for accepted in accepted_values):
            deltas.append(field)

    if request.preset not in {
        neutral.preset,
        materialised_signed.preset,
        effective.preset,
    }:
        deltas.append("preset")

    for field in SIGNED_VEHICLE_FORBIDDEN_OVERRIDE_FIELDS:
        if getattr(request, field) is not None:
            deltas.append(field)

    # Re-run every validator after materialising signed values without
    # collapsing sealed internal RunRequest subtypes to the public base model.
    # ``model_copy(update=...)`` deliberately skips validation.
    from ._run_request_resolution import (
        _revalidate_preserving_concrete_request_type,
    )

    validated = _revalidate_preserving_concrete_request_type(effective)
    return validated, tuple(sorted(set(deltas)))
