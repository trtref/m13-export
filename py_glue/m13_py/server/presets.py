"""Phase 11 J-11.4.7 — Catalog-driven rocket presets.

Until J-11.4.7 this module shipped two synthetic dictionaries
(``single_stage_tactical`` + ``boost_glide``) that duplicated the physics
carried by the on-disk fleet — a Single-Source-of-Truth violation. The
presets are now generated from the same catalog the rockets API exposes
(24 entries after the Session 1 SSOT promotion), with the two legacy
names kept as aliases so existing callers (mission template,
fleet-validation gate, smoke tests) keep resolving without surprise.

Session 2 SSOT migration (2026-05-19) repointed the rocket catalog at
``web/public/data/rocket_models/`` (see
``docs/system/ROCKET_DATA_SSOT_PLAN.md`` §5.2). This module is unchanged
by that move except for the docstrings: the catalog lookup flows through
``rockets._discover_catalog`` which now walks the SSOT tree directly.

Each builder returns a fully-wired tuple of models ready to be passed
into ``m13_py.sim.Simulator``.

@req SR-DATA-001
"""

from __future__ import annotations

import logging
import math
import dataclasses
import hashlib
import json
import tempfile
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

import numpy as np
import yaml

import m13_py
from m13_py.csv_table import read_csv_path

from . import rockets as _rockets_mod
from . import propulsion_factory as _propulsion_factory
from . import _csv_envelope  # J-R-CSV-ENV Rule #32 + Rule #13 CSV envelope
from ._propulsion_consistency import realized_solid_burn_time_s
from ._mass_semantics import (
    COMPONENT_STACK,
    normalize_stage_mass_semantics,
    resolve_full_cg_x,
    uses_configuration_snapshots,
    validate_snapshot_mass_order,
)
from .earth_model_policy import DEFAULT_ROUND_EARTH_GRAVITY_MODEL
from .integrator_policy import DEFAULT_SIM_DT_S, DEFAULT_SIM_INTEGRATOR
from .gnc_config import GncDiscreteCommandsConfig

# J-EXPERT-D10.RULE92 (2026-06-05) — Rule #92 Runtime Catalog Integrity.
# `ensure_verified_for_run` is the mtime-cached wrapper around
# Rule #68's `verify_rocket_integrity`. Called at the top of every
# `build_simulator*` so the run path NEVER reads tampered catalog
# files silently — the F-EXPERT-D10 founding gap.
from . import catalog_integrity

logger = logging.getLogger(__name__)

D2R = math.pi / 180.0


def _read_system_csv_lines(path: Path) -> List[str]:
    """Return header + data rows after applying the shared CSV envelope."""

    table = read_csv_path(path)
    return [
        ",".join(table.header.cells),
        *[",".join(record.cells) for record in table.rows],
    ]


@dataclass(frozen=True)
class _AeroCsvTextOverride:
    """Operator-authored CSV table carried on RunRequest."""

    text: str
    filename: str


@dataclass(frozen=True)
class _StageAeroWireInputs:
    """Validated per-stage aero inputs in the factory's native shapes."""

    grid: Optional[
        Tuple[
            List[float],
            List[float],
            List[List[float]],
            List[List[float]],
            List[List[float]],
        ]
    ]
    filename: Optional[str]
    tables: Optional[Mapping[str, _AeroCsvTextOverride]]
    damping_units: Optional[str]

    @property
    def authored(self) -> bool:
        return self.grid is not None or bool(self.tables)


def _stage_aero_wire_inputs(stage_override: Mapping[str, Any]) -> _StageAeroWireInputs:
    """Validate and materialize one stage's authored aerodynamic decks.

    REST requests have already crossed ``StageOverrideSpec``. Re-validating
    the nested objects here also protects direct factory callers and keeps a
    malformed operator deck from being mistaken for absent catalog data.
    """
    from .schemas import AeroOverrideSpec, AeroTableOverrideSpec

    raw_grid = stage_override.get("aero_override")
    grid = None
    filename = None
    if raw_grid is not None:
        grid_spec = AeroOverrideSpec.model_validate(raw_grid)
        grid = (
            list(grid_spec.mach_axis),
            list(grid_spec.alpha_axis_deg),
            [list(row) for row in grid_spec.ca],
            [list(row) for row in grid_spec.cn],
            [list(row) for row in grid_spec.cm],
        )
        filename = grid_spec.source_filename

    raw_tables = stage_override.get("aero_table_overrides")
    table_map: Optional[Dict[str, _AeroCsvTextOverride]] = None
    if raw_tables:
        table_map = {}
        for raw_table in raw_tables:
            table_spec = AeroTableOverrideSpec.model_validate(raw_table)
            if table_spec.kind in table_map:
                raise ValueError(
                    "per-stage aero_table_overrides contains duplicate kind "
                    f"{table_spec.kind!r}"
                )
            table_map[table_spec.kind] = _AeroCsvTextOverride(
                text=table_spec.to_csv_text(),
                filename=(
                    table_spec.source_filename or f"{table_spec.kind}.csv"
                ),
            )

    damping_units = stage_override.get("aero_damping_units")
    has_damping = bool(table_map and "damping_coeffs" in table_map)
    if has_damping != (damping_units is not None):
        raise ValueError(
            "per-stage aero_damping_units and damping_coeffs override "
            "must be supplied together"
        )
    if damping_units is not None:
        _damping_units_enum(str(damping_units))

    if stage_override.get("aero_preset") == "custom-csv" and grid is None:
        raise ValueError(
            "per-stage custom-csv selection requires aero_override; "
            "refusing to fall back to catalog aerodynamics"
        )

    return _StageAeroWireInputs(
        grid=grid,
        filename=filename,
        tables=table_map,
        damping_units=(str(damping_units) if damping_units is not None else None),
    )


def _materialize_aero_csv_override(kind: str, override: _AeroCsvTextOverride) -> Path:
    """Write authored CSV text to a deterministic /tmp path for existing loaders.

    The catalog loaders are the single source of truth for CSV schema and
    physical-envelope checks. They take ``Path`` today, so this bridge keeps
    those parsers instead of cloning them. The filename is hash-derived from
    content + kind (not random) so repeated identical requests are deterministic.
    """

    digest = hashlib.sha256(f"{kind}\n{override.text}".encode("utf-8")).hexdigest()[:24]
    root = Path(tempfile.gettempdir()) / "jihad_aero_table_overrides"
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{digest}_{kind}.csv"
    path.write_text(override.text, encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# J-R7.7.5.15 — Per-stage preset record.
#
# Pre-J-R7.7.5.15 a ``RocketPreset`` carried scalar mass / thrust / inertia
# values, which forced the run pipeline to consume only the booster stage's
# physics even when the wizard advertised multi-stage flight (Rule #16
# violation, F12 fault class). ``StagePreset`` is the per-stage record
# that the catalog loader builds for every ``rocket_properties.yaml`` +
# ``thrust_curve.csv`` pair under ``<rocket>/stages/`` (or the flat-fallback
# tree). The active runtime path consumes the list end-to-end:
#
#   * ``_mass_properties`` builds the multi-stage ``MassPropertiesModel``
#     dict-list directly from ``RocketPreset.stages`` so the C++ side
#     advances ``current_stage_idx`` at separation events.
#   * ``_build_propulsion`` (legacy solid path) concatenates per-stage
#     thrust curves with cumulative time offsets so the single
#     ``PropulsionModel`` instance feeds the simulator continuous thrust
#     across the staged burn boundary.
#   * The simulator's separation hook (``simulator.cpp::step``, gated on
#     ``mass_model_->is_multi_stage``) snaps ``state_(13)`` to the
#     post-jettison total at every separation, so the integrator sees
#     the mass discontinuity instantaneously.
#
# Single-stage rockets continue to ship a 1-element ``stages`` list whose
# scalars equal the booster's; the legacy scalar fields on ``RocketPreset``
# remain populated for backward-compat callers that read ``preset.mass_dry``
# directly (smoke tests, mission template, fleet validation). Single-stage
# bit-exactness is preserved because the C++ ``MassPropertiesModel``
# never advances ``current_stage_idx`` when ``num_stages == 1``.
#
# @req SR-DSN-MULTISTAGE-WIRE-001
@dataclass
class StagePreset:
    """One stage of a multi-stage rocket — mass + propulsion + inertia."""

    name: str
    mass_dry: float
    mass_propellant: float
    burn_time_s: float
    thrust_times_s: List[float] = field(default_factory=list)
    thrust_profile_n: List[float] = field(default_factory=list)
    # J-FAULT.CAT5.MDOT-WIRE (2026-06-08) — per-stage mass-flow time
    # series in kg/s, parallel to ``thrust_profile_n`` (same length +
    # same time grid). Populated by the catalog reader from the third
    # column of ``thrust_curve.csv`` (which every catalog file already
    # carries — see ``rockets.py::_load_thrust_curve`` row[2] parse).
    #
    # Empty list ⇒ legacy thrust-proportional auto-generation in the
    # C++ ``PropulsionModel`` ctor (bit-exact pre-WIRE behaviour for
    # callers that construct ``StagePreset`` directly without a CSV).
    #
    # Non-empty ⇒ flows to ``PropulsionModel(mass_flow_data=...)`` so
    # the runtime mass timeline reflects the real fuel-burn profile
    # (progressive / regressive / multi-pulse / dual-thrust archetypes
    # all benefit; uniform synthetic curves stay byte-identical because
    # uniform-mdot equals the thrust-proportional auto-generation
    # exactly for constant Isp).
    #
    # @req SR-DSN-PROPELLANT-MDOT-001
    mdot_profile_kg_s: List[float] = field(default_factory=list)
    # J-PROP.NOZZLE-EXIT — explicit nozzle exit area (m²) the simulator
    # uses for thrust altitude correction
    # (``F_alt = F_SL + (P_SL - P_amb)·A_exit``). Authored directly in the
    # rocket data (catalog ``stages[].solid.nozzle_exit_area_m2`` or the
    # wizard's Propulsion composer) rather than back-derived from an
    # SL/vac thrust split. 0.0 ⇒ altitude correction DISABLED (the legacy
    # solid path's historic behaviour, bit-exact for every direct-
    # construction caller and any catalog rocket that omits the field).
    # Populated by ``_build_stage_preset`` (catalog) and
    # ``_apply_stage_overrides`` (wizard run requests); read back in
    # ``_build_propulsion``'s legacy-solid path.
    nozzle_exit_area_m2: float = 0.0
    # Static nozzle exit pressure Pe [Pa] used by the pressure-thrust term
    # F = F_curve + (Pe - P_ambient) * Ae.  None preserves the historical
    # sea-level reference used by every catalog that predates this field.
    nozzle_exit_pressure_pa: Optional[float] = None
    # J-MC.15.THRUST-MOMENT-ARM — nozzle exit-plane station from nose (m).
    # Enables the thrust-misalignment moment arm: M = (station - CG(t)) × F.
    # 0.0 ⇒ auto-derive from geometry.length_m (nozzle at aft end).
    nozzle_station_from_nose_m: float = 0.0
    inertia_dry: Tuple[float, float, float] = (3.5, 35.0, 35.0)
    inertia_full: Tuple[float, float, float] = (5.0, 60.0, 60.0)
    xcg_dry: float = 1.20
    xcg_full: float = 1.50
    # J-MASS-REACH (2026-06-22) — frozen snapshot of the CATALOG design
    # CG (i.e. ``xcg_full`` BEFORE any operator ``mass_override`` is
    # applied). Set once at catalog-load time (``_build_preset_from_
    # entry`` + ``_build_stage_preset``) and NEVER mutated by
    # ``_apply_stage_overrides`` — so the C++ ``AerodynamicsModel::
    # moment_reference_point`` (which the aero-moment transfer uses as
    # the fixed reference for ``delta_x = cg_position − ref``) is the
    # catalog design CG, while ``xcg_full`` (potentially mutated by
    # the operator's ``mass_override.cg_x_m``) is what
    # ``MassPropertiesModel::get_cg_location(t)`` returns.
    #
    # This decoupling is what closes the Rule #99 silent-backdoor gap:
    # an operator-authored CG override moves ``cg_position`` but NOT
    # ``moment_reference_point`` ⇒ ``delta_x ≠ 0`` ⇒ the live pitching/
    # yawing-moment transfer fires (ΔCM = −CN·Δx_cg/D_body). On the
    # nominal run (no override) the two are equal ⇒ ``delta_x = 0`` ⇒
    # byte-exact (Rule #20).
    #
    # When 0.0 (default) the aero builder uses ``xcg_full`` as the
    # reference — preserving bit-exact backward compat for callers
    # that don't set this field yet (legacy test fixtures).
    xcg_full_nominal_catalog: float = 0.0
    # Axial station (m from nose) about which this stage's aerodynamic
    # moment tables are defined. None retains the historical wet-CG anchor.
    moment_reference_point_m: Optional[float] = None
    moment_reference_semantics: str = "fixed_reference_station"
    # Unit basis of Cmq/Cnq/Clp/Clnr/Cyr in this configuration's deck.
    damping_units: str = "per_radian"
    # Frame used by the source deck's p/q/r damping coordinates.
    damping_rate_reference: str = "coordinate_relative"
    low_mach_policy: str = "hold_lowest_slice"
    static_alpha_policy: str = "hold_authored_envelope"
    sideslip_angle_policy: str = "three_dimensional_velocity"
    force_application_policy: str = "crossflow_energy_guard"
    ca_angle_policy: str = "total_angle"
    # Third-axis semantics of Reynolds-aware CA tables.
    ca_reynolds_coordinate: str = "dimensionless"
    inertia_interpolation: str = "cholesky_spd"
    use_inertia_derivative: bool = True
    # Aerodynamic reference geometry authored for THIS stage/configuration.
    # These fields travel with the stage CG so a per-stage coefficient table
    # can never be paired with the full-vehicle S_ref/D_body by construction.
    # ``None`` is a legacy direct-construction sentinel; the stage-aero view
    # then inherits the rocket-level value explicitly.
    reference_area_m2: Optional[float] = None
    # Diameter used to dimensionalise this stage's aerodynamic coefficient
    # deck.  This may differ from the physical body diameter below.
    reference_diameter_m: Optional[float] = None
    body_diameter_m: Optional[float] = None
    # Physical shell wall for this configuration/stage, in metres. Zero means
    # unauthored and disables the reduced-order structural estimate. It is not
    # inherited across a separation boundary (except root -> stage 0).
    wall_thickness_m: float = 0.0
    has_motor: bool = True
    # Default `Burnout` is retained only for unsigned/native construction.
    # Vehicle-authored runs explicitly project Manual and the GNC composer
    # then replaces it with the signed logical condition set. Final stages
    # never fire because no sequential successor exists.
    separation_trigger: str = "Burnout"
    # J-R7.7.5.23 — Per-stage fin authoring. None ⇒ inherit from the
    # rocket-level catalog default in `_make_aero`. Multi-stage rockets
    # may have different control surfaces per stage (booster tail-only,
    # sustainer canard-or-both) so the wizard authors them per-stage.
    fin_location: Optional[str] = None  # "tail" | "canard" | "both"
    fin_count: Optional[int] = None  # 2..8
    fin_config: Optional[str] = None  # "X" | "+"
    # Stable identity of a physical fin set across configuration snapshots.
    # Runtime physics uses fin_location; this id preserves continuity for
    # provenance, UI grouping, and duplicate-surface prevention.
    fin_set_id: Optional[str] = None
    # J-R7.7.5.23 — Per-stage canard panel geometry. Mirror of
    # `schemas.CanardGeomSpec` (snake_case keys: root_chord_m,
    # tip_chord_m, span_m, sweep_deg, thickness_m,
    # position_from_tail_m). None ⇒ no canard authored. Honored only
    # when `fin_location in ('canard', 'both')`. The downstream
    # consumers today: signed YAML round-trip (J-R7.7.5.23 ✅) +
    # design-time WASM Barrowman (already wired via `draftToDesignSpec
    # `). Full C++ aero CN/CM increment from these dimensions is
    # tracked as `canard-aero-cpp-coefficient-grid` MOCK_DEBT.
    canard_geom: Optional[Dict[str, float]] = None
    # J-R7.11.2 Phase C — Schema v3 fields (mirror of StageSpec in
    # vehicles.py + universal_spec_v2.json minor=3). All optional;
    # legacy presets keep `None` and the runtime falls back to implicit
    # behaviour (role inferred from position, cold staging by default,
    # 0 ignition delay, 0 coast). Wired through ``_apply_stage_overrides``
    # and ``_build_preset_from_entry`` (inline-stages path) so wizard
    # authoring + catalog migration both propagate the values.
    role: Optional[str] = None  # boost|sustain|cruise|terminal|coast|payload_bus|spacer|kick_motor
    separation_mode: Optional[str] = None  # hot|cold|fairing|mirv|parallel
    ignition_delay_s: Optional[float] = None  # negative = hot stage overlap
    # Signed GNC-owned logical boundary policy.  Vehicle/catalog stages never
    # populate it; the run composer injects it after the GNC authority is
    # selected.
    gnc_separation_logic: Optional[Dict[str, Any]] = None
    # FRG-COMP-007 — authorable separation-thruster ring. The dictionary
    # mirrors schemas.SeparationDeviceSpec. None is the no-device identity.
    separation_device: Optional[Dict[str, Any]] = None
    # Per-stage axial length (m). Closes the Rule #16 F12 gap discovered
    # 2026-05-24: Page 1.2 multi-stage block authored per-stage lengths
    # that only reached the 3D viewer + total-length auto-sync. Now
    # propagated through `_apply_stage_overrides` + the inline-stages
    # path so the runtime can see what the operator typed.
    #
    # Immediate consumer: `_apply_stage_overrides` length-sum consistency
    # check (warns when sum drifts from `preset.L_ref` > 10 mm).
    #
    # C++ consumer (J-R7.31.8): `_mass_properties` forwards `length_m` to
    # pybind → `StagePropertiesConfig.axial_length_m`. After cold staging,
    # `MassPropertiesModel::remaining_authored_axial_length_m()` drives
    # `AerodynamicsModel::set_reference_length()` in `Simulator::step`.
    #
    # @req SR-DSN-MULTISTAGE-LENGTH-001
    length_m: Optional[float] = None
    # J-R7.11.13c — Per-stage TPS authoring blob. Closes
    # `MOCK_DEBT::wire-per-stage-tps-ui-followup`.
    #
    # Pre-J-R7.11.13c the Page 1.8 per-stage tabs authored distinct
    # (material, thickness) tuples that survived /api/vehicles
    # round-trip but were DROPPED at the wizard↔sim boundary because
    # neither `StageOverrideSpec` (Pydantic) nor `StagePreset`
    # (dataclass) carried a `thermal` field. The C++ runtime swap
    # (`Simulator::set_per_stage_ablation_models`) shipped in
    # J-R7.11.13b but had nothing distinct to swap — every stage used
    # the rocket-level material even when the operator typed cork for
    # the booster and carbon-carbon for the warhead.
    #
    # Now: `_apply_stage_overrides` captures
    # `stages_override[i].thermal` here, and
    # `_configure_per_stage_ablation` builds one index-aligned contract
    # per physical stage: model, nose radius, initial thickness, and
    # material identity. None ⇒ the rocket-level
    # `RunRequest.{enable_ablation, ablation_material,
    # tps_thickness_mm, nose_radius_m}` values apply to this stage.
    #
    # Shape mirrors `schemas.VehicleThermalSpec` (snake_case keys:
    # `enable_ablation`, `ablation_material`, `tps_thickness_mm`,
    # `nose_radius_m`) so wire-side validation and dataclass storage
    # use identical field names.
    #
    # @req SR-DSN-MULTISTAGE-THERMAL-001 Rule #16
    thermal: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict:
        return {
            "name": self.name,
            "mass_dry": self.mass_dry,
            "mass_propellant": self.mass_propellant,
            "burn_time_s": self.burn_time_s,
            "thrust_times_s": list(self.thrust_times_s),
            "thrust_profile_n": list(self.thrust_profile_n),
            "mdot_profile_kg_s": list(self.mdot_profile_kg_s),
            "nozzle_exit_area_m2": self.nozzle_exit_area_m2,
            "nozzle_exit_pressure_pa": self.nozzle_exit_pressure_pa,
            "inertia_dry": list(self.inertia_dry),
            "inertia_full": list(self.inertia_full),
            "xcg_dry": self.xcg_dry,
            "xcg_full": self.xcg_full,
            "xcg_full_nominal_catalog": self.xcg_full_nominal_catalog,
            "moment_reference_point_m": self.moment_reference_point_m,
            "moment_reference_semantics": self.moment_reference_semantics,
            "damping_units": self.damping_units,
            "damping_rate_reference": self.damping_rate_reference,
            "low_mach_policy": self.low_mach_policy,
            "static_alpha_policy": self.static_alpha_policy,
            "sideslip_angle_policy": self.sideslip_angle_policy,
            "force_application_policy": self.force_application_policy,
            "ca_angle_policy": self.ca_angle_policy,
            "ca_reynolds_coordinate": self.ca_reynolds_coordinate,
            "inertia_interpolation": self.inertia_interpolation,
            "use_inertia_derivative": self.use_inertia_derivative,
            "reference_area_m2": self.reference_area_m2,
            "reference_diameter_m": self.reference_diameter_m,
            "body_diameter_m": self.body_diameter_m,
            "has_motor": self.has_motor,
            "separation_trigger": self.separation_trigger,
            "fin_location": self.fin_location,
            "fin_count": self.fin_count,
            "fin_config": self.fin_config,
            "fin_set_id": self.fin_set_id,
            "canard_geom": dict(self.canard_geom) if self.canard_geom else None,
            "role": self.role,
            "separation_mode": self.separation_mode,
            "ignition_delay_s": self.ignition_delay_s,
            "gnc_separation_logic": (
                dict(self.gnc_separation_logic)
                if self.gnc_separation_logic is not None
                else None
            ),
            "separation_device": (
                dict(self.separation_device)
                if self.separation_device is not None
                else None
            ),
            "length_m": self.length_m,
            "thermal": dict(self.thermal) if self.thermal else None,
        }


def _validate_parallel_stage_contract(
    stages: List[StagePreset], *, semantics: str, source: str
) -> None:
    """Validate the shared core→strap-on ownership contract.

    A parallel record is a physical child of the nearest preceding
    non-parallel core.  Record count and current cursor position never infer
    that ownership.
    """

    last_core_index: Optional[int] = None
    for index, stage in enumerate(stages):
        if (stage.separation_mode or "").lower() != "parallel":
            last_core_index = index
            continue
        if semantics != COMPONENT_STACK:
            raise ValueError(
                f"{source}: parallel strap-ons require component_stack "
                "stage mass semantics"
            )
        if last_core_index is None:
            raise ValueError(
                f"{source}: parallel stage {index + 1} must follow a "
                "non-parallel core"
            )
        if (
            not stage.has_motor
            or stage.mass_propellant <= 0.0
            or stage.burn_time_s <= 0.0
        ):
            raise ValueError(
                f"{source}: parallel stage {index + 1} must be powered and "
                "have positive propellant mass and burn time"
            )
        if stage.ignition_delay_s not in (None, 0.0):
            raise ValueError(
                f"{source}: parallel stage {index + 1} starts with its core; "
                "ignition_delay_s must be 0 or omitted"
            )
        owner = stages[last_core_index]
        if owner.ignition_delay_s not in (None, 0.0):
            raise ValueError(
                f"{source}: parallel stage {index + 1} requires owning "
                f"core {last_core_index + 1} to have zero ignition delay; "
                "hot/cold delayed owner clocks are not representable by "
                "the native mass cursor"
            )
        if (
            stage.separation_trigger == "Burnout"
            and owner.separation_trigger == "Burnout"
            and stage.burn_time_s > owner.burn_time_s + 1e-9
        ):
            raise ValueError(
                f"{source}: parallel stage {index + 1} would separate after "
                f"its owning core {last_core_index + 1} burns out"
            )


@dataclass
class RocketPreset:
    name: str
    description: str
    mass_dry: float
    mass_propellant: float
    burn_time_s: float
    thrust_profile_n: List[float] = field(default_factory=list)
    thrust_times_s: List[float] = field(default_factory=list)
    # J-FAULT.CAT5.MDOT-WIRE (2026-06-08) — single-stage mirror of
    # ``StagePreset.mdot_profile_kg_s``. Populated by
    # ``_build_preset_from_entry`` from the third column of the
    # rocket's ``thrust_curve.csv``. Empty ⇒ legacy thrust-proportional
    # auto-generation (Rule #20 bit-exact for direct-construction
    # callers like test fixtures).
    #
    # @req SR-DSN-PROPELLANT-MDOT-001
    mdot_profile_kg_s: List[float] = field(default_factory=list)
    S_ref: float = 0.05
    L_ref: float = 0.20
    D_body: float = 0.20
    # Inertia + CG carried explicitly so the simulator builder doesn't have
    # to guess synthetic constants. ``inertia_*`` follow the [Ixx, Iyy, Izz]
    # convention used by the legacy YAML files.
    inertia_dry: Tuple[float, float, float] = (3.5, 35.0, 35.0)
    inertia_full: Tuple[float, float, float] = (5.0, 60.0, 60.0)
    xcg_dry: float = 1.20
    xcg_full: float = 1.50
    # J-MASS-REACH (2026-06-22) — rocket-level mirror of
    # ``StagePreset.xcg_full_nominal_catalog``. Set once at catalog-load
    # time; never touched by ``_apply_stage_overrides``. Used by
    # ``_synthetic_aero`` + ``_aero_from_grid`` as the
    # ``moment_reference_point`` argument so the aero-moment transfer
    # reference stays anchored to the catalog design CG even when the
    # operator overrides ``xcg_full``. See the StagePreset docstring
    # earlier in this file for the full parity-invariant reasoning.
    xcg_full_nominal_catalog: float = 0.0
    # Catalog-declared coefficient reduction station. Kept separate from
    # live/overridden CG so the reference-point transfer remains physical.
    moment_reference_point_m: Optional[float] = None
    moment_reference_semantics: str = "fixed_reference_station"
    # Unit basis of the rotational-rate damping derivative deck.
    damping_units: str = "per_radian"
    damping_rate_reference: str = "coordinate_relative"
    low_mach_policy: str = "hold_lowest_slice"
    static_alpha_policy: str = "hold_authored_envelope"
    sideslip_angle_policy: str = "three_dimensional_velocity"
    force_application_policy: str = "crossflow_energy_guard"
    ca_angle_policy: str = "total_angle"
    ca_reynolds_coordinate: str = "dimensionless"
    # Variable-mass rotational plant policies. These are catalog-authored
    # general model selections, not vehicle-identity switches.
    inertia_interpolation: str = "cholesky_spd"
    use_inertia_derivative: bool = True
    # J-R7.7.5.24 — optional structural wall thickness in SI metres.
    # 0.0 ⇒ disabled (Rule #16: factory does not build a StructuralModel
    # and the simulator stays legacy bit-exact). Populated by
    # ``_build_preset_from_entry`` from ``_YamlProps.wall_thickness_m``.
    wall_thickness_m: float = 0.0
    # Mirror of ``D_body`` exposed under the canonical SI name for the
    # structural binding (``attach_structural_model_default``) which
    # takes ``diameter_m``. Synthesised in ``__post_init__`` from
    # ``D_body`` if not set explicitly.
    body_diameter_m: float = 0.0
    # J-R7.7.5.15 — Per-stage breakout. Length-1 for single-stage rockets;
    # length-N for multi-stage where N matches the catalog's
    # ``<rocket>/stages/`` enumeration. The list is always populated by
    # ``_build_preset_from_entry``; legacy callers that construct a
    # ``RocketPreset`` directly (test fixtures) get a 1-element list
    # synthesised from the scalars in ``__post_init__``.
    stages: List[StagePreset] = field(default_factory=list)
    stage_mass_semantics: str = COMPONENT_STACK
    # J-AIR.1.1 (G2) — DERIVED unpowered-glide marker (Rule #37): True when the
    # vehicle carries zero propellant AND its thrust curve has no positive
    # samples (dart/spice glide bombs, HGV darts). Set by
    # ``_build_preset_from_entry`` from the catalog's intrinsic physics — never
    # hand-declared. Consumed by the run endpoint to (a) admit the zero-thrust
    # preset into the registry instead of silently dropping it, and (b) gate it
    # to air-launch + glide (a glide weapon cannot ground-launch — Rule #18).
    is_unpowered_glide: bool = False
    # Optional live propulsion source authored by the canonical catalog.
    # An explicit RunRequest propulsion_override outranks it; absent catalog
    # data retains the legacy solid-CSV path.
    catalog_propulsion_override: Optional[Any] = None
    # WING_LIFTING_SURFACE_MODELING_PLAN.md — optional fixed lifting surface.
    # None ⇒ wingless ⇒ bit-exact (Rule #20): no CN/CA wing increment, no CP
    # shift. Populated by ``_build_preset_from_entry`` from the catalog
    # ``geometry.wing_set`` and by the run endpoint from a wizard-authored
    # ``wing_override``. Keys mirror jihad::design::WingSetGeom (count,
    # root_chord_m, tip_chord_m, span_m, sweep_deg, position_from_nose_m,
    # incidence_deg). Consumed in ``_make_aero`` (CN/CA grid injection, Rule #16).
    wing_set: Optional[Dict[str, float]] = None

    def __post_init__(self) -> None:
        if self.moment_reference_semantics not in {
            "fixed_reference_station",
            "coefficient_about_live_cg",
        }:
            raise ValueError(
                "moment_reference_semantics must be "
                "fixed_reference_station or coefficient_about_live_cg"
            )
        if (
            self.moment_reference_semantics == "coefficient_about_live_cg"
            and self.moment_reference_point_m is not None
        ):
            raise ValueError(
                "coefficient_about_live_cg forbids moment_reference_point_m"
            )
        # J-R7.7.5.24 — mirror D_body into body_diameter_m when caller
        # omits it. Keeps the structural binding caller-friendly without
        # forcing every fixture to set both fields.
        if self.body_diameter_m <= 0.0 and self.D_body > 0.0:
            object.__setattr__(self, "body_diameter_m", self.D_body)
        # Backward-compat: when a caller constructs a ``RocketPreset`` with
        # only the scalar fields populated (mission file template, smoke
        # tests, hand-authored fixtures), synthesise a 1-element ``stages``
        # list from those scalars so every consumer can iterate without a
        # length check. Multi-stage rockets always pass an explicit list,
        # so this branch is purely the legacy path.
        if not self.stages:
            self.stages = [
                StagePreset(
                    name=self.name,
                    mass_dry=self.mass_dry,
                    mass_propellant=self.mass_propellant,
                    burn_time_s=self.burn_time_s,
                    thrust_times_s=list(self.thrust_times_s),
                    thrust_profile_n=list(self.thrust_profile_n),
                    # J-FAULT.CAT5.MDOT-WIRE — mirror the rocket-level
                    # mdot profile into the synthesised single stage
                    # so the legacy direct-construction path also
                    # benefits from the real fuel-burn curve.
                    mdot_profile_kg_s=list(self.mdot_profile_kg_s),
                    inertia_dry=self.inertia_dry,
                    inertia_full=self.inertia_full,
                    xcg_dry=self.xcg_dry,
                    xcg_full=self.xcg_full,
                    xcg_full_nominal_catalog=(
                        self.xcg_full_nominal_catalog
                        if self.xcg_full_nominal_catalog > 0.0
                        else self.xcg_full
                    ),
                    moment_reference_point_m=self.moment_reference_point_m,
                    moment_reference_semantics=self.moment_reference_semantics,
                    damping_units=self.damping_units,
                    damping_rate_reference=self.damping_rate_reference,
                    low_mach_policy=self.low_mach_policy,
                    static_alpha_policy=self.static_alpha_policy,
                    sideslip_angle_policy=self.sideslip_angle_policy,
                    force_application_policy=self.force_application_policy,
                    ca_angle_policy=self.ca_angle_policy,
                    ca_reynolds_coordinate=self.ca_reynolds_coordinate,
                    inertia_interpolation=self.inertia_interpolation,
                    use_inertia_derivative=self.use_inertia_derivative,
                    reference_area_m2=self.S_ref,
                    reference_diameter_m=self.D_body,
                    body_diameter_m=self.body_diameter_m,
                    wall_thickness_m=self.wall_thickness_m,
                    length_m=self.L_ref,
                    has_motor=any(t > 0.0 for t in self.thrust_profile_n)
                    if self.thrust_profile_n
                    else self.mass_propellant > 0.0,
                    separation_trigger="Burnout",
                )
            ]
        self.stage_mass_semantics = normalize_stage_mass_semantics(
            self.stage_mass_semantics,
            stage_count=len(self.stages),
            source=f"RocketPreset {self.name!r}",
        )
        _validate_parallel_stage_contract(
            self.stages,
            semantics=self.stage_mass_semantics,
            source=f"RocketPreset {self.name!r}",
        )
        validate_snapshot_mass_order(
            [
                {
                    "mass_dry_kg": stage.mass_dry,
                    "mass_propellant_kg": stage.mass_propellant,
                }
                for stage in self.stages
            ],
            semantics=self.stage_mass_semantics,
            source=f"RocketPreset {self.name!r}",
        )

    @property
    def is_multi_stage(self) -> bool:
        return len(self.stages) > 1

    def to_dict(self) -> Dict:
        return {
            "name": self.name,
            "description": self.description,
            "mass_dry": self.mass_dry,
            "mass_propellant": self.mass_propellant,
            "burn_time_s": self.burn_time_s,
            "thrust_profile_n": list(self.thrust_profile_n),
            "thrust_times_s": list(self.thrust_times_s),
            "mdot_profile_kg_s": list(self.mdot_profile_kg_s),
            "S_ref": self.S_ref,
            "L_ref": self.L_ref,
            "D_body": self.D_body,
            "inertia_dry": list(self.inertia_dry),
            "inertia_full": list(self.inertia_full),
            "xcg_dry": self.xcg_dry,
            "xcg_full": self.xcg_full,
            "moment_reference_point_m": self.moment_reference_point_m,
            "moment_reference_semantics": self.moment_reference_semantics,
            "damping_units": self.damping_units,
            "damping_rate_reference": self.damping_rate_reference,
            "low_mach_policy": self.low_mach_policy,
            "static_alpha_policy": self.static_alpha_policy,
            "sideslip_angle_policy": self.sideslip_angle_policy,
            "force_application_policy": self.force_application_policy,
            "ca_reynolds_coordinate": self.ca_reynolds_coordinate,
            "inertia_interpolation": self.inertia_interpolation,
            "use_inertia_derivative": self.use_inertia_derivative,
            "is_unpowered_glide": self.is_unpowered_glide,
            "catalog_propulsion_kind": (
                self.catalog_propulsion_override.kind
                if self.catalog_propulsion_override is not None
                else "solid"
            ),
            "stage_mass_semantics": self.stage_mass_semantics,
            "stages": [s.to_dict() for s in self.stages],
        }


def _stage_aero_preset(preset: RocketPreset, stage_idx: int) -> RocketPreset:
    """Return the physical reference contract for one active configuration.

    Slot 0 is the intact launch vehicle and therefore keeps the rocket-level
    reference geometry and nominal CG.  Slot ``i > 0`` is the configuration
    selected after separation ``i`` and must use the corresponding stage's
    authored coefficient reference: S_ref, L_ref, D_body, and nominal wet CG.

    The helper is the single choke point used by every catalog, wizard, and
    degraded/synthetic per-stage aero build.  Keeping table selection outside
    this function is intentional: choosing a different coefficient source may
    replace the table, but must never replace the physical identity of the
    vehicle configuration that consumes it.
    """
    if stage_idx < 0 or stage_idx >= len(preset.stages):
        raise ValueError(
            f"_stage_aero_preset: stage_idx={stage_idx} out of range for "
            f"{preset.name!r} ({len(preset.stages)} stages)"
        )
    if stage_idx == 0:
        return preset

    stage = preset.stages[stage_idx]
    s_ref_m2 = (
        float(stage.reference_area_m2)
        if stage.reference_area_m2 is not None
        else float(preset.S_ref)
    )
    reference_diameter_m = (
        float(stage.reference_diameter_m)
        if stage.reference_diameter_m is not None
        else float(preset.D_body)
    )
    geometry_diameter_m = (
        float(stage.body_diameter_m)
        if stage.body_diameter_m is not None
        else float(preset.body_diameter_m)
    )
    l_ref_m = float(stage.length_m) if stage.length_m is not None else float(preset.L_ref)
    nominal_cg_m = (
        float(stage.xcg_full_nominal_catalog)
        if stage.xcg_full_nominal_catalog > 0.0
        else float(stage.xcg_full)
    )

    for field_name, value in (
        ("reference_area_m2", s_ref_m2),
        ("reference_diameter_m", reference_diameter_m),
        ("body_diameter_m", geometry_diameter_m),
        ("length_m", l_ref_m),
    ):
        if not math.isfinite(value) or value <= 0.0:
            raise ValueError(
                f"_stage_aero_preset: {preset.name!r} stage {stage_idx} "
                f"({stage.name!r}) has invalid {field_name}={value!r}"
            )
    if not math.isfinite(nominal_cg_m) or nominal_cg_m < 0.0:
        raise ValueError(
            f"_stage_aero_preset: {preset.name!r} stage {stage_idx} "
            f"({stage.name!r}) has invalid nominal CG={nominal_cg_m!r} m"
        )

    projected_stage = dataclasses.replace(
        stage,
        # Separation fields describe this record's relationship to its parent
        # sequence.  This object is a one-stage aerodynamic projection, not a
        # runnable child without its core, so retaining those fields would
        # fabricate an ownerless Parallel vehicle and trip the runtime guard.
        separation_mode=None,
        ignition_delay_s=None,
        separation_device=None,
    )

    return dataclasses.replace(
        preset,
        name=f"{preset.name}:{stage.name}",
        mass_dry=stage.mass_dry,
        mass_propellant=stage.mass_propellant,
        burn_time_s=stage.burn_time_s,
        thrust_profile_n=list(stage.thrust_profile_n),
        thrust_times_s=list(stage.thrust_times_s),
        mdot_profile_kg_s=list(stage.mdot_profile_kg_s),
        S_ref=s_ref_m2,
        L_ref=l_ref_m,
        D_body=reference_diameter_m,
        body_diameter_m=geometry_diameter_m,
        inertia_dry=stage.inertia_dry,
        inertia_full=stage.inertia_full,
        xcg_dry=stage.xcg_dry,
        xcg_full=stage.xcg_full,
        xcg_full_nominal_catalog=nominal_cg_m,
        moment_reference_point_m=stage.moment_reference_point_m,
        moment_reference_semantics=stage.moment_reference_semantics,
        damping_units=stage.damping_units,
        damping_rate_reference=stage.damping_rate_reference,
        low_mach_policy=stage.low_mach_policy,
        static_alpha_policy=stage.static_alpha_policy,
        sideslip_angle_policy=stage.sideslip_angle_policy,
        force_application_policy=stage.force_application_policy,
        ca_angle_policy=stage.ca_angle_policy,
        ca_reynolds_coordinate=stage.ca_reynolds_coordinate,
        inertia_interpolation=stage.inertia_interpolation,
        use_inertia_derivative=stage.use_inertia_derivative,
        stages=[projected_stage],
        # This object is an isolated, already-selected flight
        # configuration used to construct the stage-local aerodynamic model;
        # it is no longer the parent sequence of mutually-exclusive
        # snapshots.  Retaining `configuration_snapshots` with one record
        # violates the mass-semantics contract in RocketPreset.__post_init__
        # and blocked every post-separation Raj reference generation before
        # the solver ran.  The original multi-stage preset remains unchanged.
        stage_mass_semantics=COMPONENT_STACK,
    )


# ---------------------------------------------------------------------------
# J-R7.7.5.22 — Wizard-authored stage override application.
#
# Closes Rule #16 / F12 for the wizard path: until J-R7.7.5.22 a 2-stage
# rocket the operator built on Page 1.3 by hitting "Add stage" on a
# blank draft never reached the simulator's multi-stage path. The
# `useSimStore` payload carried only a `preset: str` catalog id; the
# wizard's `vehicle.draft.stages` array was dropped at the
# wizard↔engine boundary.
#
# `_apply_stage_overrides` rebuilds `preset.stages` from a list of
# wire-shaped dicts (`StageOverrideSpec.model_dump()` output) so the
# rest of the pipeline (`_mass_properties`, `_build_propulsion`,
# `FlightPhaseManager`, `Simulator::step` separation hook) consumes
# wizard-authored physics unchanged.
#
# Heuristics fill the fields the wizard does not author yet:
#
#   * Per-stage inertia tensor — slender-cylinder approximation from
#     `mass + D_body` (`_stage_inertia_heuristic`).
#   * Per-stage CG — half the rocket-level CG so each stage's CG falls
#     near its own mid-section. A future Page 1.6 per-stage mass
#     authoring will replace this with operator data.
#   * Thrust curve — trapezoidal profile (5% ramp / flat / 5% taper)
#     from `nominal_thrust_n` and `burn_time_s`. When the wizard
#     omits both `nominal_thrust_n` and `isp_s`, the heuristic falls
#     back to the preset stage's catalog thrust curve so a partial
#     override (mass-only authoring) still produces a viable run.
#
# @req SR-DSN-MULTISTAGE-WIRE-002 Rule #16 wizard closure
# ---------------------------------------------------------------------------
_G0_MS2 = 9.80665


def _stage_inertia_heuristic(mass_kg: float, d_body_m: float) -> Tuple[float, float, float]:
    """Approximate (Ixx, Iyy, Izz) for a stage modelled as a slender
    cylinder with diameter ``d_body_m`` and total mass ``mass_kg``.

    Slender-body assumption: stage length ≈ 5 × diameter (typical
    L/D for booster / sustainer stages on tactical and sounding
    rockets). Symmetric tensor (Iyy = Izz) per the axisymmetric
    rocket convention. Values are conservative — within ~30 % of
    measured catalog inertia for the rockets in
    `web/public/data/rocket_models/` — and only consumed when the
    wizard has not authored per-stage mass properties yet (Page 1.6
    rocket-level Iyy/Izz are used as the rocket-level fallback
    elsewhere; this helper is per-stage).

    Used by `_apply_stage_overrides` when rebuilding `StagePreset`
    records from wizard input.
    """
    if d_body_m <= 0.0:
        d_body_m = 0.20  # safe fallback for blank / unconfigured drafts
    if mass_kg <= 0.0:
        return (0.0, 0.0, 0.0)
    r = 0.5 * d_body_m
    length_m = 5.0 * d_body_m
    Ixx = 0.5 * mass_kg * r * r
    Iyy = (1.0 / 12.0) * mass_kg * (3.0 * r * r + length_m * length_m)
    return (float(Ixx), float(Iyy), float(Iyy))


def _sync_single_stage_mass(
    stages: List["StagePreset"],
    *,
    mass_dry: float,
    mass_propellant: float,
    xcg_dry: float,
    xcg_full: float,
    inertia_dry: Tuple[float, float, float],
    inertia_full: Tuple[float, float, float],
) -> List["StagePreset"]:
    """Rule #16 F12 closure (2026-05-25) — propagate rocket-level mass
    overrides into ``stages[0]`` so single-stage runs are internally
    consistent.

    Called by ``build_simulator_with_aero_report`` immediately after
    ``dataclasses.replace`` updates the rocket-level scalars
    (``preset.mass_dry``, ``mass_propellant``, ``xcg_*``, ``inertia_*``).
    Without this sync, ``_mass_properties(preset)`` reads from
    ``preset.stages[0]`` (which holds the catalog values, shared by
    reference through ``dataclasses.replace``) while
    ``_build_propulsion(preset)`` reads from ``preset.mass_propellant``
    (the updated rocket-level scalar) — producing trajectories where
    the engine burns the override propellant but the rocket starts at
    the catalog mass.

    Single-stage-only contract — enforced at the CALLER (the
    ``mass_override`` apply block in ``build_simulator_with_aero_report``)
    by the gate ``if mass_override and len(preset.stages) < 2``. The
    wizard side has its own gate in ``useSimStore.ts:1801-1815``
    (``mass_override=null`` whenever ``stages.length >= 2``). Together
    the two gates make this helper unreachable on multi-stage presets;
    if a future refactor removes the caller gate, the helper would
    silently overwrite ``stages[0]`` only and leave ``stages[1..N]``
    untouched — a partial application that this docstring used to
    document as "tolerated" but the F-STAGE-1 / J-R-MASS-1 closure
    (2026-06-02) classified as a Rule #41 physical-quantity handoff
    discontinuity (F36-class). The structured warning
    ``_warnings.collect_mass_override_multistage_warnings``
    surfaces the drop to API callers so the wizard contract is the
    OPTIMISATION, not the only line of defence.

    Returns a NEW list (caller-owned) so the original ``preset.stages``
    reference (still shared by ``__post_init__`` lazy synthesis fallback)
    is left untouched.

    @req SR-DSN-MASS-WIRE-001 SR-DSN-PAYLOAD-WIRE-001 Rule #16 F12 closure
    """
    if not stages:
        # ``RocketPreset.__post_init__`` synthesises a 1-element list when
        # ``stages`` is empty, so this branch is only hit by callers that
        # bypass ``__post_init__`` (raw dataclass.__init__). The wizard
        # path always has stages populated by ``_build_preset_from_entry``.
        return list(stages)
    head = dataclasses.replace(
        stages[0],
        mass_dry=mass_dry,
        mass_propellant=mass_propellant,
        xcg_dry=xcg_dry,
        xcg_full=xcg_full,
        inertia_dry=inertia_dry,
        inertia_full=inertia_full,
        has_motor=mass_propellant > 0.0,
    )
    return [head, *stages[1:]]


def _apply_stage_overrides(
    preset: "RocketPreset",
    stages_override: List[Dict[str, Any]],
    stage_mass_semantics: str = COMPONENT_STACK,
) -> "RocketPreset":
    """Return a new RocketPreset whose ``stages`` list is rebuilt from
    the wizard-authored override dicts.

    The returned preset preserves the source preset's global geometry
    (S_ref, L_ref, D_body, rocket-level inertia / xcg) so the
    aerodynamics + structural paths stay bit-exact; only the per-stage
    physics (mass, thrust, separation) is replaced.

    Wizard contract is documented on
    `schemas.StageOverrideSpec`. Empty / None ``stages_override`` is
    a no-op (callers gate on truthiness).

    @req SR-DSN-MULTISTAGE-WIRE-002
    """
    n = len(stages_override)
    semantics = normalize_stage_mass_semantics(
        stage_mass_semantics,
        stage_count=n,
        source="stages_override",
    )
    new_stages: List["StagePreset"] = []
    for idx, sov in enumerate(stages_override):
        name = str(sov.get("name") or f"Stage {idx + 1}")
        mass_dry = float(sov["mass_dry_kg"])
        mass_prop = float(sov["mass_propellant_kg"])
        burn_time = float(sov["burn_time_s"])
        nominal_thrust = sov.get("nominal_thrust_n")
        isp_s = sov.get("isp_s")

        # Resolve thrust curve. Priority:
        #   0. propulsion_spec (Rule #31) — full engine pre-bake for
        #      non-solid upper stages (liquid / hybrid). Uses the real
        #      LiquidEngine / HybridEngine C++ step loop so the sim
        #      produces the same curve as the preview endpoint.
        #   1. explicit nominal_thrust_n → trapezoidal approximation
        #   2. derive from m_dot * g0 * Isp → trapezoidal
        #   3. inherit from preset.stages[idx] (partial override, mass-only)
        propulsion_spec = sov.get("propulsion_spec")
        engine_prebaked = False
        thrust_times: List[float] = []
        thrust_n: List[float] = []
        # J-CAT-CURVE-REACH — real per-sample mdot from a curve-mode solid
        # load (populated in the solid+curve branch below). Takes priority
        # over the uniform-mdot synthesis so the override path emits the
        # SAME mass-flow array the catalog preset path emits.
        prebaked_mdot_profile: Optional[List[float]] = None

        if propulsion_spec is not None:
            spec_kind = propulsion_spec.get("kind", "solid")
            if spec_kind == "liquid" and propulsion_spec.get("liquid"):
                try:
                    liq = propulsion_spec["liquid"]
                    liq_spec = _propulsion_factory.build_liquid_spec(
                        name=liq.get("name", name),
                        mode=liq.get("mode", "pressure_fed"),
                        nominal_thrust_sl_N=float(liq.get("nominal_thrust_sl_N", 0)),
                        nominal_thrust_vac_N=float(liq.get("nominal_thrust_vac_N", 0)),
                        isp_sl_s=float(liq.get("isp_sl_s", 0)),
                        isp_vac_s=float(liq.get("isp_vac_s", 250)),
                        chamber_pressure_Pa=float(liq.get("chamber_pressure_Pa", 3e6)),
                        nozzle_expansion_ratio=float(liq.get("nozzle_expansion_ratio", 10)),
                        mixture_ratio=float(liq.get("mixture_ratio", 2.5)),
                    )
                    throttle_cmd = float(liq.get("throttle", liq.get("throttle_command", 1.0)))
                    t_data, f_data, _, _ = _propulsion_factory.simulate_liquid_burn(
                        liq_spec,
                        mass_prop,
                        throttle_command=throttle_cmd,
                    )
                    thrust_times = list(t_data)
                    thrust_n = list(f_data)
                    burn_time = thrust_times[-1] if thrust_times else burn_time
                    engine_prebaked = True
                except Exception:  # allow-silent-except: best-effort liquid preview, trapezoidal fallback (J-R7.7.0)
                    pass
            elif spec_kind == "hybrid" and propulsion_spec.get("hybrid"):
                try:
                    hyb = propulsion_spec["hybrid"]
                    hyb_spec = _propulsion_factory.build_hybrid_spec(
                        name=hyb.get("name", name),
                        fuel_density_kg_m3=float(hyb.get("fuel_density_kg_m3", 900)),
                        grain_outer_radius_m=float(hyb.get("grain_outer_radius_m", 0.05)),
                        grain_inner_radius_m=float(hyb.get("grain_inner_radius_m", 0.02)),
                        grain_length_m=float(hyb.get("grain_length_m", 0.3)),
                        regression_a=float(hyb.get("regression_a", 0.036)),
                        regression_n=float(hyb.get("regression_n", 0.6)),
                        regression_m=float(hyb.get("regression_m", 0.0)),
                        c_star_m_s=float(hyb.get("c_star_m_s", 1500)),
                        nozzle_throat_m=float(hyb.get("nozzle_throat_m", 0.015)),
                        nozzle_exit_m=float(hyb.get("nozzle_exit_m", 0.04)),
                        max_ox_flow_kg_s=float(hyb.get("max_ox_flow_kg_s", 0.5)),
                    )
                    ox_cmd = float(
                        hyb.get("oxidizer_flow_command_kg_s", hyb.get("max_ox_flow_kg_s", 0.5))
                    )
                    t_data, f_data, _, _ = _propulsion_factory.simulate_hybrid_burn(
                        hyb_spec,
                        mass_prop,
                        oxidizer_flow_command_kg_s=ox_cmd,
                    )
                    thrust_times = list(t_data)
                    thrust_n = list(f_data)
                    burn_time = thrust_times[-1] if thrust_times else burn_time
                    engine_prebaked = True
                except Exception:  # allow-silent-except: best-effort hybrid preview, trapezoidal fallback (J-R7.7.0)
                    pass
            elif (
                spec_kind == "solid"
                and propulsion_spec.get("propulsion_mode") == "curve"
                and propulsion_spec.get("thrust_curve_ref")
            ):
                # J-CAT-CURVE-REACH (2026-07-09) — Rule #101/#100 sim-path
                # convergence + Rule #34 estimate-vs-truth closure. A catalog
                # clone / signed solid stage carries its REAL time-varying
                # thrust via ``thrust_curve_ref`` (e.g.
                # "Qabthah1/thrust_curve.csv") with ``propulsion_mode ==
                # "curve"``. Pre-fix the override rebuild had NO solid+curve
                # branch, so ``nominal_thrust_n`` (a display-only AVERAGE
                # thrust preview) fell through to a constant-thrust trapezoid
                # (priority 1 below) — the signed-vehicle run flew a
                # materially different trajectory than the catalog preset run
                # (HIT ~2.7 m degraded to MISS ~535 m for Qabthah1). Load the
                # SAME CSV bytes the catalog preset path loads
                # (``_stage_preset_from_paths``) so both paths converge.
                try:
                    _curve_path = _rockets_mod._CANONICAL_ROCKET_BASE / str(
                        propulsion_spec["thrust_curve_ref"]
                    )
                    _pts, _curve_burn, _pk, _imp = _rockets_mod._load_thrust_curve(
                        _curve_path,
                        allow_zero_thrust=(mass_prop <= 0.0),
                    )
                    thrust_times = [p.t_s for p in _pts]
                    thrust_n = [p.thrust_n for p in _pts]
                    prebaked_mdot_profile = [p.mdot_kg_s for p in _pts]
                    if _curve_burn > 0.0:
                        burn_time = _curve_burn
                    engine_prebaked = True
                except (OSError, ValueError, KeyError, TypeError, AttributeError):
                    # allow-silent-except: best-effort curve load; a corrupt
                    # ref falls back to the scalar trapezoid below rather than
                    # failing the whole run.
                    pass

        # Rule #31 — Explicit thrust profile for dual-thrust SRMs.
        # When present, use the time-thrust pairs directly instead of
        # the scalar trapezoidal approximation.
        stage_thrust_profile = sov.get("thrust_profile")
        authored_mdot_profile: Optional[List[float]] = None
        if not engine_prebaked and stage_thrust_profile:
            try:
                thrust_times = [float(p["t_s"]) for p in stage_thrust_profile]
                thrust_n = [float(p["thrust_n"]) for p in stage_thrust_profile]
                if all("mdot_kg_s" in p for p in stage_thrust_profile):
                    authored_mdot_profile = [float(p["mdot_kg_s"]) for p in stage_thrust_profile]
                if len(thrust_times) >= 2 and thrust_times[-1] > 0:
                    burn_time = thrust_times[-1]
                    engine_prebaked = True
            except (KeyError, TypeError, ValueError):
                pass  # fall through to trapezoidal

        if not engine_prebaked:
            derived_thrust: Optional[float] = None
            if nominal_thrust is not None and float(nominal_thrust) > 0.0:
                derived_thrust = float(nominal_thrust)
                # J-GAP25 — propellant-consistency clip (Rule #84 pre-flight↔
                # runtime, Rule #100 sim-path convergence, Rule #23 shared
                # helper). The composer's `/api/propulsion/preview` already caps
                # the solid burn at the propellant budget ("physics-limited to
                # X s"); apply the SAME clip here so the trapezoid — and the
                # burn the simulator actually flies — matches that value instead
                # of the raw requested window. Without it the C++
                # PropulsionModel (mdot ∝ thrust · m_p/I_total) stretched the
                # requested burn to consume the propellant over the full window,
                # burning at a silently lowered effective Isp (preview 19.5 s vs
                # run 30 s for an over-consumed triple). No-op when isp / prop
                # are absent or the triple is already consistent (Rule #20:
                # every existing consistent-triple run stays bit-identical).
                if isp_s is not None and float(isp_s) > 0.0 and mass_prop > 0.0 and burn_time > 0.0:
                    burn_time = realized_solid_burn_time_s(
                        derived_thrust, float(isp_s), burn_time, mass_prop
                    )
            elif isp_s is not None and float(isp_s) > 0.0 and burn_time > 0.0 and mass_prop > 0.0:
                mdot = mass_prop / burn_time
                derived_thrust = mdot * _G0_MS2 * float(isp_s)

            if derived_thrust is not None and derived_thrust > 0.0 and burn_time > 0.0:
                ramp = max(0.05 * burn_time, 1e-3)
                taper = max(0.05 * burn_time, 1e-3)
                thrust_times = [0.0, ramp, max(burn_time - taper, ramp + 1e-9), burn_time]
                thrust_n = [0.0, derived_thrust, derived_thrust, 0.0]
            elif idx < len(preset.stages):
                ref = preset.stages[idx]
                thrust_times = list(ref.thrust_times_s)
                thrust_n = list(ref.thrust_profile_n)
            elif burn_time > 0.0:
                thrust_times = [0.0, burn_time]
                thrust_n = [0.0, 0.0]
            else:
                thrust_times = []
                thrust_n = []

        # Two-stage records use configuration snapshots: entry 0 is the
        # complete intact rocket, not a booster component. When the wire
        # omits authored CG/inertia, preserve the rocket-level intact
        # anchors instead of applying the legacy component-stack heuristic.
        if n == 1 or (n == 2 and idx == 0):
            xcg_dry_stage = preset.xcg_dry
            xcg_full_stage = preset.xcg_full
        else:
            frac = (idx + 0.5) / float(n)  # mid of stage idx within [0, 1]
            # Scale rocket-level CG by 2*frac so the stages span [0, 2*xcg].
            scale = 2.0 * frac
            xcg_dry_stage = preset.xcg_dry * scale
            xcg_full_stage = preset.xcg_full * scale

        sep_trigger = str(sov.get("separation_trigger") or "Burnout")
        # Final stage's separation never fires (C++ guard); we still
        # record the wizard's choice for round-trip integrity.

        # J-R7.7.5.23 — fin authoring + canard geometry. Optional on
        # the wire; None ⇒ inherit from the catalog stage when present
        # so the run stays bit-exact when the wizard omits these.
        fin_loc = sov.get("fin_location")
        fin_count = sov.get("fin_count")
        fin_config = sov.get("fin_config")
        fin_set_id = sov.get("fin_set_id")
        canard = sov.get("canard_geom")
        if canard is not None and not isinstance(canard, dict):
            # Defensive — Pydantic validation already enforced shape,
            # but a hand-crafted caller could pass an object.
            try:
                canard = dict(canard)
            except (TypeError, ValueError):
                canard = None

        # J-R7.11.2 Phase C — propagate v3 schema fields to the
        # constructed StagePreset so the multi-stage runtime sees the
        # operator's physical role/separation mode plus the GNC-projected
        # ignition delay and logical separation policy.
        role = sov.get("role")
        sep_mode = sov.get("separation_mode")
        ign_delay = sov.get("ignition_delay_s")
        gnc_separation_logic = sov.get("gnc_separation_logic")
        if gnc_separation_logic is not None and not isinstance(
            gnc_separation_logic, dict
        ):
            gnc_separation_logic = dict(gnc_separation_logic)
        separation_device = sov.get("separation_device")
        if separation_device is None and idx < len(preset.stages):
            separation_device = preset.stages[idx].separation_device
        elif separation_device is not None and not isinstance(
            separation_device, dict
        ):
            separation_device = dict(separation_device)
        reference_diameter_raw = sov.get("reference_diameter_m")
        if reference_diameter_raw is None:
            reference_diameter_m = (
                preset.stages[idx].reference_diameter_m
                if idx < len(preset.stages)
                and preset.stages[idx].reference_diameter_m is not None
                else preset.D_body
            )
        else:
            reference_diameter_m = float(reference_diameter_raw)
        reference_area_raw = sov.get("reference_area_m2")
        if reference_area_raw is None:
            reference_area_m2 = (
                preset.stages[idx].reference_area_m2
                if idx < len(preset.stages)
                and preset.stages[idx].reference_area_m2 is not None
                else preset.S_ref
            )
        else:
            reference_area_m2 = float(reference_area_raw)
        # Rule #16 closure (Page 1.2 per-stage length, 2026-05-24).
        # Captured here; the immediate consumer is the length-sum
        # consistency check below the stage-construction loop.
        length_m_raw = sov.get("length_m")
        stage_length_m = (
            float(length_m_raw)
            if isinstance(length_m_raw, (int, float)) and length_m_raw > 0
            else None
        )
        # J-R7.11.4 Phase E — Per-stage authored mass (Rule #16 closure
        # for Page 1.6 multi-stage wizard drafts). When `mass_properties`
        # is non-null on the wire, use the operator's wet/dry anchors
        # verbatim instead of the slender-cylinder heuristic — closes
        # the F12 fault class where Page 1.6 captured per-stage Iyy/Izz
        # but the run path silently fell back to D_body-derived numbers.
        mp_authored = sov.get("mass_properties")
        if isinstance(mp_authored, dict):
            wet = mp_authored.get("wet") or {}
            dry = mp_authored.get("dry") or {}
            wet_inertia = wet.get("inertia_kgm2")
            dry_inertia = dry.get("inertia_kgm2")
            if (
                isinstance(wet_inertia, (list, tuple))
                and len(wet_inertia) == 3
                and isinstance(dry_inertia, (list, tuple))
                and len(dry_inertia) == 3
            ):
                inertia_full_override = tuple(float(c) for c in wet_inertia)
                inertia_dry_override = tuple(float(c) for c in dry_inertia)
            else:
                inertia_full_override = None
                inertia_dry_override = None
            wet_cg = wet.get("cg_x_m")
            dry_cg = dry.get("cg_x_m")
            xcg_full_override = float(wet_cg) if isinstance(wet_cg, (int, float)) else None
            xcg_dry_override = float(dry_cg) if isinstance(dry_cg, (int, float)) else None
        else:
            inertia_full_override = None
            inertia_dry_override = None
            xcg_full_override = None
            xcg_dry_override = None

        # J-R7.11.13c — Per-stage TPS authoring capture. Closes
        # `MOCK_DEBT::wire-per-stage-tps-ui-followup`.
        #
        # The wire payload (`schemas.StageOverrideSpec.thermal`,
        # mirror of `vehicles.py::ThermalSpec`) carries the 4 ablation
        # fields when the operator authored the per-stage tab on Page
        # 1.8. We normalise to a dict on the dataclass so the
        # per-stage ablation block in
        # `build_simulator_with_aero_report` can consume it without
        # re-validating Pydantic on every tick.
        #
        # None ⇒ rocket-level `RunRequest.{enable_ablation,
        # ablation_material, tps_thickness_mm, nose_radius_m}` fields
        # apply to this stage (bit-exact pre-J-R7.11.13c fallback).
        #
        # @req SR-DSN-MULTISTAGE-THERMAL-001
        stage_thermal_raw = sov.get("thermal")
        if isinstance(stage_thermal_raw, dict) and stage_thermal_raw:
            stage_thermal: Optional[Dict[str, Any]] = {
                "enable_ablation": bool(stage_thermal_raw.get("enable_ablation", False)),
                "ablation_material": str(
                    stage_thermal_raw.get("ablation_material", "carbon-carbon")
                ),
                "tps_thickness_mm": float(stage_thermal_raw.get("tps_thickness_mm", 5.0)),
                "nose_radius_m": float(stage_thermal_raw.get("nose_radius_m", 0.05)),
            }
        else:
            stage_thermal = None

        # J-FAULT.CAT5.MDOT-WIRE (2026-06-08) — derive mdot for the
        # override path. We don't have a real mdot curve here (the
        # wizard payload only specifies thrust shape, not mass-flow),
        # so synthesise a uniform mdot that respects ∫mdot dt =
        # mass_propellant (matches what the C++ thrust-proportional
        # auto-generation would compute, but produces the same array
        # the catalog path now emits — Rule #23 single shape).
        # When ``preset.stages[idx]`` had a real mdot (the catalog
        # carried it pre-override) we inherit it verbatim.
        stage_mdot_override: List[float] = []
        if prebaked_mdot_profile is not None and len(prebaked_mdot_profile) == len(thrust_times):
            # J-CAT-CURVE-REACH — real per-sample mdot from the solid curve.
            stage_mdot_override = prebaked_mdot_profile
        elif authored_mdot_profile is not None and len(authored_mdot_profile) == len(thrust_times):
            stage_mdot_override = authored_mdot_profile
        elif thrust_times and burn_time > 0.0 and mass_prop > 0.0:
            uniform_mdot = mass_prop / burn_time
            stage_mdot_override = [uniform_mdot if abs(f) > 0.0 else 0.0 for f in thrust_n]
        elif idx < len(preset.stages) and preset.stages[idx].mdot_profile_kg_s:
            stage_mdot_override = list(preset.stages[idx].mdot_profile_kg_s)

        # J-PROP.NOZZLE-EXIT — explicit nozzle exit area from the wizard's
        # Propulsion composer. A partial override that omits the field
        # inherits the catalog stage's authored value (so changing only
        # mass doesn't silently disable altitude correction). Absent on
        # both sides ⇒ 0.0 ⇒ correction off (bit-exact legacy).
        _nea_override = sov.get("nozzle_exit_area_m2")
        if isinstance(_nea_override, (int, float)) and float(_nea_override) >= 0.0:
            stage_nozzle_exit_area = float(_nea_override)
        elif idx < len(preset.stages):
            stage_nozzle_exit_area = preset.stages[idx].nozzle_exit_area_m2
        else:
            stage_nozzle_exit_area = 0.0

        _nep_override = sov.get("nozzle_exit_pressure_pa")
        if isinstance(_nep_override, (int, float)) and float(_nep_override) > 0.0:
            stage_nozzle_exit_pressure = float(_nep_override)
        elif idx < len(preset.stages):
            stage_nozzle_exit_pressure = preset.stages[idx].nozzle_exit_pressure_pa
        else:
            stage_nozzle_exit_pressure = None

        _nes_override = sov.get("nozzle_exit_station_from_nose_m")
        if isinstance(_nes_override, (int, float)) and float(_nes_override) >= 0.0:
            stage_nozzle_station = float(_nes_override)
        elif idx < len(preset.stages):
            stage_nozzle_station = preset.stages[idx].nozzle_station_from_nose_m
        else:
            stage_nozzle_station = 0.0

        new_stages.append(
            StagePreset(
                name=name,
                mass_dry=mass_dry,
                mass_propellant=mass_prop,
                burn_time_s=burn_time,
                thrust_times_s=thrust_times,
                thrust_profile_n=thrust_n,
                mdot_profile_kg_s=stage_mdot_override,
                nozzle_exit_area_m2=stage_nozzle_exit_area,
                nozzle_exit_pressure_pa=stage_nozzle_exit_pressure,
                nozzle_station_from_nose_m=stage_nozzle_station,
                inertia_dry=(
                    inertia_dry_override
                    if inertia_dry_override is not None
                    else (
                        preset.inertia_dry
                        if n == 2 and idx == 0
                        else _stage_inertia_heuristic(mass_dry, preset.D_body)
                    )
                ),
                inertia_full=(
                    inertia_full_override
                    if inertia_full_override is not None
                    else (
                        preset.inertia_full
                        if n == 2 and idx == 0
                        else _stage_inertia_heuristic(mass_dry + mass_prop, preset.D_body)
                    )
                ),
                xcg_dry=xcg_dry_override if xcg_dry_override is not None else xcg_dry_stage,
                xcg_full=xcg_full_override if xcg_full_override is not None else xcg_full_stage,
                # J-MASS-REACH (2026-06-22) — preserve the CATALOG design
                # CG snapshot across the wizard override rebuild. The
                # override may replace ``xcg_full`` (operator authored
                # mass_override.cg_x_m); this nominal field stays anchored
                # to the catalog value so the aero builder's
                # ``moment_reference_point`` doesn't follow the override
                # and ``delta_x ≠ 0`` correctly fires the moment transfer.
                xcg_full_nominal_catalog=(
                    preset.stages[idx].xcg_full_nominal_catalog
                    if idx < len(preset.stages)
                    and preset.stages[idx].xcg_full_nominal_catalog > 0.0
                    else (xcg_full_stage if xcg_full_override is None else xcg_full_override)
                ),
                moment_reference_point_m=(
                    preset.stages[idx].moment_reference_point_m
                    if idx < len(preset.stages)
                    else preset.moment_reference_point_m
                ),
                moment_reference_semantics=(
                    preset.stages[idx].moment_reference_semantics
                    if idx < len(preset.stages)
                    else preset.moment_reference_semantics
                ),
                damping_units=(
                    preset.stages[idx].damping_units
                    if idx < len(preset.stages)
                    else preset.damping_units
                ),
                damping_rate_reference=(
                    preset.stages[idx].damping_rate_reference
                    if idx < len(preset.stages)
                    else preset.damping_rate_reference
                ),
                low_mach_policy=(
                    preset.stages[idx].low_mach_policy
                    if idx < len(preset.stages)
                    else preset.low_mach_policy
                ),
                static_alpha_policy=(
                    preset.stages[idx].static_alpha_policy
                    if idx < len(preset.stages)
                    else preset.static_alpha_policy
                ),
                sideslip_angle_policy=(
                    preset.stages[idx].sideslip_angle_policy
                    if idx < len(preset.stages)
                    else preset.sideslip_angle_policy
                ),
                force_application_policy=(
                    preset.stages[idx].force_application_policy
                    if idx < len(preset.stages)
                    else preset.force_application_policy
                ),
                ca_angle_policy=(
                    str(sov["ca_angle_policy"])
                    if sov.get("ca_angle_policy") is not None
                    else (
                        preset.stages[idx].ca_angle_policy
                        if idx < len(preset.stages)
                        else preset.ca_angle_policy
                    )
                ),
                ca_reynolds_coordinate=(
                    preset.stages[idx].ca_reynolds_coordinate
                    if idx < len(preset.stages)
                    else preset.ca_reynolds_coordinate
                ),
                reference_area_m2=(
                    reference_area_m2
                ),
                reference_diameter_m=(
                    reference_diameter_m
                ),
                body_diameter_m=(
                    preset.stages[idx].body_diameter_m
                    if idx < len(preset.stages) and preset.stages[idx].body_diameter_m is not None
                    else preset.D_body
                ),
                wall_thickness_m=(
                    preset.stages[idx].wall_thickness_m
                    if idx < len(preset.stages)
                    else (preset.wall_thickness_m if idx == 0 else 0.0)
                ),
                has_motor=mass_prop > 0.0,
                separation_trigger=sep_trigger,
                fin_location=fin_loc,
                fin_count=fin_count,
                fin_config=fin_config,
                fin_set_id=(
                    str(fin_set_id)
                    if isinstance(fin_set_id, str) and fin_set_id.strip()
                    else (preset.stages[idx].fin_set_id if idx < len(preset.stages) else None)
                ),
                canard_geom=canard,
                role=str(role) if isinstance(role, str) else None,
                separation_mode=str(sep_mode) if isinstance(sep_mode, str) else None,
                ignition_delay_s=float(ign_delay) if isinstance(ign_delay, (int, float)) else None,
                gnc_separation_logic=(
                    dict(gnc_separation_logic)
                    if isinstance(gnc_separation_logic, dict)
                    else None
                ),
                separation_device=(
                    dict(separation_device)
                    if isinstance(separation_device, dict)
                    else None
                ),
                length_m=(
                    stage_length_m
                    if stage_length_m is not None
                    else (
                        preset.stages[idx].length_m
                        if len(stages_override) == len(preset.stages) and idx < len(preset.stages)
                        else None
                    )
                ),
                thermal=stage_thermal,
            )
        )

    if not new_stages:
        return preset

    # Rule #16 closure (Page 1.2 per-stage length, 2026-05-24).
    #
    # Immediate consumer of per-stage `length_m`: component stacks must
    # sum to ``preset.L_ref``. Two-stage records are configuration
    # snapshots instead, so entry 0 itself must match the intact length;
    # adding entry 1 would double-count the post-separation vehicle.
    # Mismatch is a soft warning
    # (not 422) because a subsequent `geometry_override` may override
    # `L_ref` again later in the pipeline (`build_simulator_with_aero_report`
    # applies stages_override first, then geometry_override). The wizard's
    # `Page12Frame.vue::setStageLength` auto-syncs the total on every
    # stage edit; a mismatch surfaces (a) regressions in that auto-sync
    # logic, or (b) programmatic callers (curl, scripts) that bypass it.
    #
    # The C++ post-separation `L_ref` consumer is wired in J-R7.31.8
    # (`Simulator::step` → `set_reference_length`).
    authored_lengths = [s.length_m for s in new_stages if s.length_m is not None and s.length_m > 0]
    if authored_lengths and len(authored_lengths) == len(new_stages):
        represented_length_m = (
            authored_lengths[0]
            if uses_configuration_snapshots(semantics)
            else sum(authored_lengths)
        )
        drift_m = abs(represented_length_m - preset.L_ref)
        if drift_m > 0.01:  # 10 mm tolerance — matches wizard input step (0.01 m)
            logger.warning(
                "stages_override represented length %.3f m != preset.L_ref %.3f m "
                "(Δ=%.3f m); the wizard auto-syncs these in "
                "Page12Frame.vue::setStageLength — a non-zero drift here "
                "suggests either a programmatic caller bypassing the "
                "sync, or a regression in the auto-sync logic. "
                "geometry_override may still override L_ref downstream. "
                "See Rule #16 (length-sum consistency).",
                represented_length_m,
                preset.L_ref,
                represented_length_m - preset.L_ref,
            )

    validate_snapshot_mass_order(
        [
            {
                "mass_dry_kg": stage.mass_dry,
                "mass_propellant_kg": stage.mass_propellant,
            }
            for stage in new_stages
        ],
        semantics=semantics,
        source="stages_override",
    )
    if uses_configuration_snapshots(semantics):
        # Entry 0 already is the complete intact vehicle at stage-1 start
        # and burnout. Summing entry 1 would count the upper stage twice.
        total_dry = new_stages[0].mass_dry
        total_prop = new_stages[0].mass_propellant
    else:
        total_dry = sum(s.mass_dry for s in new_stages)
        total_prop = sum(s.mass_propellant for s in new_stages)
    longest_burn = max(s.burn_time_s for s in new_stages)

    return RocketPreset(
        name=preset.name,
        description=f"{preset.description} (+ wizard stages_override)",
        mass_dry=total_dry,
        mass_propellant=total_prop,
        burn_time_s=longest_burn,
        thrust_profile_n=new_stages[0].thrust_profile_n,
        thrust_times_s=new_stages[0].thrust_times_s,
        S_ref=(
            float(new_stages[0].reference_area_m2)
            if new_stages[0].reference_area_m2 is not None
            else preset.S_ref
        ),
        L_ref=preset.L_ref,
        # Entry zero is the active configuration at t=0. Keeping the root
        # aerodynamic contract aligned with it makes a one-stage
        # stages_override physically effective too; pre-fix these two fields
        # only affected the later per-stage swap branch and were dead on a
        # single-stage run.
        D_body=(
            float(new_stages[0].reference_diameter_m)
            if new_stages[0].reference_diameter_m is not None
            else preset.D_body
        ),
        inertia_dry=preset.inertia_dry,
        inertia_full=preset.inertia_full,
        xcg_dry=preset.xcg_dry,
        xcg_full=preset.xcg_full,
        # J-MASS-REACH (2026-06-22) — preserve the CATALOG design CG
        # snapshot across the rebuild. ``preset.xcg_full_nominal_catalog``
        # was captured at registry-build time and must survive the
        # override rebuild so the aero builder sees the catalog design
        # CG as ``moment_reference_point`` (not the override-affected
        # ``xcg_full``).
        xcg_full_nominal_catalog=preset.xcg_full_nominal_catalog,
        moment_reference_point_m=preset.moment_reference_point_m,
        moment_reference_semantics=preset.moment_reference_semantics,
        damping_units=preset.damping_units,
        damping_rate_reference=preset.damping_rate_reference,
        low_mach_policy=preset.low_mach_policy,
        static_alpha_policy=preset.static_alpha_policy,
        sideslip_angle_policy=preset.sideslip_angle_policy,
        force_application_policy=preset.force_application_policy,
        ca_angle_policy=new_stages[0].ca_angle_policy,
        ca_reynolds_coordinate=preset.ca_reynolds_coordinate,
        inertia_interpolation=preset.inertia_interpolation,
        use_inertia_derivative=preset.use_inertia_derivative,
        wall_thickness_m=preset.wall_thickness_m,
        body_diameter_m=preset.body_diameter_m,
        stages=new_stages,
        stage_mass_semantics=semantics,
        catalog_propulsion_override=preset.catalog_propulsion_override,
    )


def _apply_gnc_discrete_commands(
    preset: RocketPreset,
    value: Any,
) -> RocketPreset:
    """Overlay GNC-owned boundary decisions on Vehicle-owned stage physics.

    The catalog and Vehicle draft own topology, mass, propulsion and geometry.
    GNC owns only the logical separation request and the following stage's
    ignition offset.  Keeping this overlay in the simulator factory makes the
    policy effective even when an untouched catalog vehicle legitimately has
    no ``stages_override`` payload.
    """

    commands = GncDiscreteCommandsConfig.model_validate(value)
    stages = list(preset.stages)
    expected_boundaries = max(0, len(stages) - 1)
    if len(commands.transitions) != expected_boundaries:
        raise ValueError(
            "GNC discrete commands describe "
            f"{len(commands.transitions) + 1} stages, but Vehicle physics "
            f"contains {len(stages)}; re-sync the GNC command design"
        )

    projected = list(stages)
    for index, command in enumerate(commands.transitions):
        if command.stage_number != index + 1:
            raise ValueError(
                f"GNC boundary {index + 1} targets stage "
                f"{command.stage_number}; sequential stage numbering is required"
            )

        if command.separation_trigger == "manual":
            separation_trigger = "Manual"
            logic = None
        else:
            separation_trigger = "Burnout"
            conditions = command.conditions
            sequence = command.sequence
            if sequence is None:
                raise ValueError(
                    f"automatic GNC boundary {command.stage_number} has no sequence"
                )
            logic = {
                "minimum_stage_elapsed_s": (
                    conditions.minimum_stage_elapsed_s
                    if conditions is not None
                    else 0.0
                ),
                "dynamic_pressure_below_pa": (
                    conditions.dynamic_pressure_below_pa
                    if conditions is not None
                    else None
                ),
                "elapsed_time_at_least_s": (
                    conditions.elapsed_time_at_least_s
                    if conditions is not None
                    else None
                ),
                "vertical_velocity_below_m_s": (
                    conditions.vertical_velocity_below_m_s
                    if conditions is not None
                    else None
                ),
                "burnout_enabled": (
                    command.separation_trigger == "burnout"
                    or bool(conditions and conditions.burnout_enabled)
                ),
                "stop_control_to_belt_s": sequence.stop_control_to_belt_s,
                "belt_to_push_s": sequence.belt_to_push_s,
                "push_to_separation_s": sequence.push_to_separation_s,
            }

        projected[index] = dataclasses.replace(
            projected[index],
            separation_trigger=separation_trigger,
            gnc_separation_logic=logic,
        )
        projected[index + 1] = dataclasses.replace(
            projected[index + 1],
            ignition_delay_s=command.ignition_delay_s,
        )

    return dataclasses.replace(preset, stages=projected)


def _apply_aero_reference_diameter_override(
    preset: RocketPreset,
    reference_diameter_m: Optional[float],
    stages_override: Optional[List[Dict[str, Any]]],
) -> RocketPreset:
    """Apply a rocket-level aerodynamic reference without changing geometry.

    The physical body diameter and reference area are independent quantities.
    A per-stage authored reference wins for that stage; the rocket-level value
    fills every other stage and the active root contract. This helper is shared
    by catalog, scratch, REST, WS, and Monte-Carlo construction paths.
    """

    if reference_diameter_m is None:
        return preset
    value = float(reference_diameter_m)
    if not math.isfinite(value) or not (0.0 < value <= 10.0):
        raise ValueError(
            "user_reference_diameter_m must be finite and in (0, 10] m"
        )

    authored_per_stage: list[Optional[float]] = []
    for raw in stages_override or []:
        stage_value = raw.get("reference_diameter_m")
        authored_per_stage.append(
            float(stage_value) if stage_value is not None else None
        )

    stages: list[StagePreset] = []
    for index, stage in enumerate(preset.stages):
        stage_value = (
            authored_per_stage[index]
            if index < len(authored_per_stage)
            else None
        )
        stages.append(
            dataclasses.replace(
                stage,
                reference_diameter_m=(
                    stage_value if stage_value is not None else value
                ),
            )
        )

    active_value = (
        authored_per_stage[0]
        if authored_per_stage and authored_per_stage[0] is not None
        else value
    )
    return dataclasses.replace(
        preset,
        D_body=float(active_value),
        stages=stages,
    )


def _apply_aero_reference_area_override(
    preset: RocketPreset,
    reference_area_m2: Optional[float],
    stages_override: Optional[List[Dict[str, Any]]],
) -> RocketPreset:
    """Apply S_ref authoring without changing physical body geometry.

    Per-stage values are the most-specific authority.  The rocket-level value
    is the single-stage/stage-zero compatibility channel; later stages retain
    their own catalog/default value unless their stage override authors one.
    """

    if reference_area_m2 is None:
        return preset
    value = float(reference_area_m2)
    if not math.isfinite(value) or not (0.0 < value <= 100.0):
        raise ValueError(
            "user_reference_area_m2 must be finite and in (0, 100] m^2"
        )

    authored_per_stage: list[Optional[float]] = []
    for raw in stages_override or []:
        stage_value = raw.get("reference_area_m2")
        authored_per_stage.append(
            float(stage_value) if stage_value is not None else None
        )

    stages: list[StagePreset] = []
    for index, stage in enumerate(preset.stages):
        stage_value = (
            authored_per_stage[index]
            if index < len(authored_per_stage)
            else None
        )
        stages.append(
            dataclasses.replace(
                stage,
                reference_area_m2=(
                    stage_value
                    if stage_value is not None
                    else value
                    if index == 0
                    else stage.reference_area_m2
                ),
            )
        )

    active_value = (
        authored_per_stage[0]
        if authored_per_stage and authored_per_stage[0] is not None
        else value
    )
    return dataclasses.replace(
        preset,
        S_ref=float(active_value),
        stages=stages,
    )


# ---------------------------------------------------------------------------
# Catalog-driven preset registry
#
# Built lazily from ``web/public/data/rocket_models/`` (the SSOT after the
# Session 2 migration — see ``docs/system/ROCKET_DATA_SSOT_PLAN.md`` §5.2)
# via the same loaders the ``/api/rockets`` router uses. The only behaviour
# that does NOT live in the catalog is the alias map below — it preserves
# the two legacy synthetic names so existing callers (FastAPI tests,
# mission file template, fleet validation entry point) keep resolving
# until they migrate to fleet ids in their own time.
# ---------------------------------------------------------------------------

# Legacy preset name → canonical fleet rocket id. Aliases resolve to a
# preset that *carries the alias name* (so ``preset.name == 'single_stage_tactical'``
# and ``preset.to_dict()['name']`` matches what callers used to see), but
# every physical attribute comes from the on-disk YAML for the target rocket.
_PRESET_ALIASES: Dict[str, str] = {
    "single_stage_tactical": "Qabthah1",
    "boost_glide": "rocket_canard_warhead_ZO_n",
}


def canonical_catalog_id(preset_name: str) -> str:
    """Return the on-disk catalog identity behind a public preset alias."""

    return _PRESET_ALIASES.get(preset_name, preset_name)

# Rule #14 + Rule #16 closure — wizard `AERO_PRESETS` enum values
# (web/src/types/enums/vehicle.generated.ts:52-58) translated to the
# canonical fleet rocket id that drives the C++ AerodynamicsModel.
#
# Pre-fix, the wizard sent literals like ``'tactical-tail'`` /
# ``'tactical-canard'`` / ``'glide'`` in ``stages_override[].aero_preset``,
# but ``get_preset()`` only accepts fleet ids + the two ``_PRESET_ALIASES``
# entries above. The KeyError was swallowed silently by the
# ``except (KeyError, ValueError, FileNotFoundError)`` handler in
# ``build_simulator_with_aero_report``, falling back to the rocket-level
# aero for every stage — so the wizard's per-stage preset choice was
# effectively dead for wizard-blank multi-stage drafts.
#
# The two sentinel values ``'custom-csv'`` and ``'empty'`` are NOT catalog
# ids. They resolve to ``None`` here, after which the caller distinguishes
# them: custom-csv must carry a stage-owned grid; empty inherits the source
# while retaining the active stage's physical reference contract.
#
# @req SR-DSN-MULTISTAGE-AERO-001 Rule #14 Rule #16
_WIZARD_AERO_PRESET_TO_CATALOG: Dict[str, Optional[str]] = {
    "tactical-tail": "Qabthah1",  # tail-fin tactical baseline
    "tactical-canard": "aim9_lite",  # canard-fin tactical baseline
    "glide": "rocket_canard_warhead_ZO_n",  # boost-glide baseline
    "custom-csv": None,  # stage-owned operator-uploaded CSV
    "empty": None,  # blank tables (unit-test sentinel)
}


def _resolve_wizard_aero_preset(name: Optional[str]) -> Optional[str]:
    """Translate a wizard `AERO_PRESETS` enum value into a catalog id.

    Returns ``None`` when the wizard sent a sentinel (`'custom-csv'` /
    `'empty'`) or a literal that does not match any wizard preset name,
    signalling to the caller that the rocket-level aero should apply
    to this stage.

    Returns the catalog id (e.g. ``'Qabthah1'``) when the wizard sent
    a translatable preset name — the caller passes that id to
    :func:`get_preset` to build a per-stage AerodynamicsModel.

    @req SR-DSN-MULTISTAGE-AERO-001 Rule #14
    """
    if name is None:
        return None
    return _WIZARD_AERO_PRESET_TO_CATALOG.get(name)


def _read_full_cg_x(yaml_path: Path, *, fallback_dry_cg_x_m: float) -> float:
    """Read the full-configuration CG using the canonical precedence."""
    try:
        raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return fallback_dry_cg_x_m
    if not isinstance(raw, dict):
        return fallback_dry_cg_x_m
    sv = raw.get("schema_version")
    is_v2 = isinstance(sv, dict) and sv.get("major") == 2
    if is_v2:
        mass = raw.get("mass") or {}
    else:
        mass = raw
    if not isinstance(mass, dict):
        return fallback_dry_cg_x_m
    return resolve_full_cg_x(mass, fallback_dry_cg_x_m=fallback_dry_cg_x_m)


def _read_wing_set(yaml_path: Path) -> Optional[Dict[str, Any]]:
    """Pull the optional ``geometry.wing_set`` block from a catalog YAML.

    WING_LIFTING_SURFACE_MODELING_PLAN.md Phase A/D. Returns a normalised
    dict of the primary wing geometry (count, root/tip chord, span, sweep,
    position, incidence) when the rocket declares a wing, else ``None`` so the
    caller stays bit-exact wingless (Rule #20). Mirrors jihad::design::WingSetGeom.

    J-WING-AERO-TOGGLE — also carries ``aero_active`` (default True): False marks
    a SHAPE-ONLY wing whose aero is already in the base CSV, so the model must
    NOT re-inject it (avoids double-count, Rule #34).
    """
    try:
        raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return None
    if not isinstance(raw, dict):
        return None
    geom = raw.get("geometry")
    ws = geom.get("wing_set") if isinstance(geom, dict) else None
    if not isinstance(ws, dict):
        return None
    count = ws.get("count")
    root = ws.get("root_chord_m")
    span = ws.get("span_m")
    # A wing needs at least a positive count, root chord and span to lift.
    if not (isinstance(count, (int, float)) and count and root and span):
        return None
    return {
        "count": int(count),
        "root_chord_m": float(root),
        "tip_chord_m": float(ws.get("tip_chord_m", 0.0) or 0.0),
        "span_m": float(span),
        "sweep_deg": float(ws.get("sweep_deg", 0.0) or 0.0),
        "position_from_nose_m": float(ws.get("position_from_nose_m", 0.0) or 0.0),
        "incidence_deg": float(ws.get("incidence_deg", 0.0) or 0.0),
        # J-WING-AERO-TOGGLE — default True (bit-exact); False ⇒ shape-only.
        "aero_active": bool(ws.get("aero_active", True)),
    }


def _read_catalog_propulsion_override(
    yaml_path: Path, *, propellant_mass_kg: float
) -> Optional[Any]:
    """Build the live turbine-engine source declared by a catalog stage."""
    raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}
    stages = raw.get("stages") if isinstance(raw, dict) else None
    if not isinstance(stages, list) or len(stages) != 1:
        return None
    stage = stages[0]
    if not isinstance(stage, dict):
        return None
    kind = stage.get("propellant")
    if kind not in {"turbofan", "turbojet"}:
        return None
    engine = stage.get(kind)
    if not isinstance(engine, dict):
        raise ValueError(
            f"{yaml_path}: propellant={kind!r} requires a populated {kind} block"
        )
    from .schemas import PropulsionOverride

    return PropulsionOverride.model_validate({
        "kind": kind,
        "propellant_mass_kg": propellant_mass_kg,
        "airbreathing": dict(engine),
    })


def _wing_geom_from_dict(ws: Optional[Dict[str, float]]):
    """Build a ``m13_py.design.WingSetGeom`` from a wing_set dict, or None.

    Single source of truth for converting the Python wing dict into the C++
    POD the wing-lift estimator (Rule #23 SSOT) consumes. Returns ``None``
    when ``ws`` is falsy so callers can skip the wing contribution entirely.
    """
    if not ws:
        return None
    g = m13_py.design.WingSetGeom()
    g.count = int(ws.get("count", 2) or 2)
    g.root_chord_m = float(ws.get("root_chord_m", 0.0) or 0.0)
    g.tip_chord_m = float(ws.get("tip_chord_m", 0.0) or 0.0)
    g.span_m = float(ws.get("span_m", 0.0) or 0.0)
    g.sweep_deg = float(ws.get("sweep_deg", 0.0) or 0.0)
    g.position_from_nose_m = float(ws.get("position_from_nose_m", 0.0) or 0.0)
    g.incidence_deg = float(ws.get("incidence_deg", 0.0) or 0.0)
    return g


# J-AIR.GNC.REALIZE.2 — slant range (m) at which an air-launch glide/cruise hands
# off from the midcourse glide/cruise law to terminal PN homing. Sized so PN
# engages near the target with a closing geometry it can null: large enough to
# cover the gliders' dive-to-target (they already crossed ~7 km range at the old
# 5 km-altitude handoff and hit) and the cruise's terminal approach, small enough
# that it is genuinely the endgame. 0 disables it (every non-free-flight run).
_TERMINAL_HOMING_RANGE_M = 6000.0


def _vehicle_declares_unpowered(yaml_path: Path, mass_propellant_kg: float) -> bool:
    """Derive whether a vehicle is intrinsically UNPOWERED (Rule #37, G2).

    A vehicle is unpowered when it carries no propellant OR every declared
    stage's vacuum Isp is below the non-propulsive floor (``_MIN_PROPULSIVE_ISP_S``).
    The second clause handles the unpowered glide bombs that keep a token
    ``mass_propellant_kg`` to pass the v2 ``stages[].propellant`` discriminator
    while declaring an absurd Isp (spice_lite: Isp = 1.0 s) — the thrust curve
    is genuinely all-zero, so the airframe glides. A real powered rocket
    declares Isp ≥ 150 s, so this never admits a corrupt powered curve.
    """
    if mass_propellant_kg <= 0.0:
        return True
    return _rockets_mod._declares_subpropulsive_isp(yaml_path)


def _read_aero_block(yaml_path: Path) -> Optional[Dict[str, str]]:
    """Read the v2 ``aero`` block from a manifest. Returns ``None`` for v1
    or when no aero CSV pointers are declared.

    The returned mapping is the ``aero`` block verbatim (CSV file names
    relative to the manifest folder). Callers resolve relative paths
    against ``yaml_path.parent``.
    """
    try:
        raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return None
    if not isinstance(raw, dict):
        return None
    sv = raw.get("schema_version")
    if not (isinstance(sv, dict) and sv.get("major") == 2):
        return None
    aero = raw.get("aero")
    if isinstance(aero, dict) and any(k.endswith("_csv") for k in aero):
        return {k: str(v) for k, v in aero.items() if isinstance(v, str)}
    return None


# ---------------------------------------------------------------------------
# Aero CSV loader — reads ``aero_coeffs.csv`` (Mach × alpha → Cd, Cn, Cm)
# from the canonical SSOT tree (``web/public/data/rocket_models/<id>/``).
#
# Long-format CSV schema (header in either spelling — the loader accepts
# both ``Cd/Cn/Cm`` legacy headers and the wizard's ``CA/CN/CM`` browser
# spelling so wizard CSV uploads and on-disk CSVs share a single parser):
#
#     # comments...
#     Mach,alpha_deg,Cd,Cn,Cm        # legacy header spelling
#     Mach,alpha_deg,CA,CN,CM        # browser (web/src/utils/aeroCsvParser)
#     0.1,0,0.228,0,0
#     0.1,2,0.244,0.469,-0.342
#     ...
#
# The loader builds a rectangular Mach × alpha grid by collecting unique
# values from each axis column. Out-of-range queries clamp at the bounds
# inside ``BoundedGridInterpolator`` (matches both the synthetic path and
# the legacy 6DOF Python loader).
#
# Unified header acceptance closes the server half of Bug #4 in the
# Rocket Data SSOT audit (see §4); the browser half (default-emitting
# ``CA/CN/CM`` with ``Cd/Cn/Cm`` accepted as alias) lands in Session 3.
#
# @req SR-AER-OVR-001
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _AeroGrid:
    """Parsed aero coefficient grid (Mach × alpha → Cd, Cn, Cm)."""

    mach_axis: List[float]
    alpha_axis: List[float]
    ca: List[float]  # row-major flattened (Mach-major)
    cn: List[float]
    cm: List[float]
    source: str  # for telemetry / AeroReport


@dataclass(frozen=True)
class _LauncherSupportCaaGrid:
    """Optional launcher-support CAA(Mach, rho*V/mu) aero table."""

    mach_axis: List[float]
    reynolds_axis_per_m: List[float]
    caa: List[float]  # row-major [Mach][Reynolds]


@dataclass(frozen=True)
class _LauncherSupportCaaResolveResult:
    interpolator: Optional[Any] = None
    source: str = "default_none"
    csv_path: Optional[str] = None
    mach_count: int = 0
    reynolds_count: int = 0


def _load_launcher_support_caa_csv(
    csv_path: Path,
) -> _LauncherSupportCaaGrid:
    """Load the optional catalog CAA surface used while launcher-supported.

    The native ``jihad::fleet`` loader is the schema/envelope/dense-grid
    authority.  Python only adapts its typed result to the existing one-shot
    interpolator construction path; it does not maintain a second CSV parser.
    """
    if not csv_path.is_file():
        raise FileNotFoundError(
            f"launcher-support CAA CSV not found: {csv_path}"
        )
    native = m13_py.fleet.load_launcher_support_caa(str(csv_path))
    return _LauncherSupportCaaGrid(
        mach_axis=list(native.mach_axis),
        reynolds_axis_per_m=list(native.reynolds_axis_per_m),
        caa=list(native.caa),
    )


def _resolve_launcher_support_caa(
    catalog_yaml_path: Optional[Path],
) -> _LauncherSupportCaaResolveResult:
    """Resolve the optional aero table without penalising other rockets."""
    if catalog_yaml_path is None:
        return _LauncherSupportCaaResolveResult()
    aero_block = _read_aero_block(catalog_yaml_path)
    if not aero_block:
        return _LauncherSupportCaaResolveResult()
    csv_rel = aero_block.get("launcher_support_caa_csv")
    if not csv_rel:
        return _LauncherSupportCaaResolveResult()

    csv_abs = (catalog_yaml_path.parent / csv_rel).resolve()
    grid = _load_launcher_support_caa_csv(csv_abs)
    return _LauncherSupportCaaResolveResult(
        interpolator=m13_py.aerodynamics.BoundedGridInterpolator(
            [
                list(grid.mach_axis),
                list(grid.reynolds_axis_per_m),
            ],
            list(grid.caa),
        ),
        source="catalog",
        csv_path=str(csv_abs),
        mach_count=len(grid.mach_axis),
        reynolds_count=len(grid.reynolds_axis_per_m),
    )


def _load_aero_coeffs_csv(csv_path: Path) -> _AeroGrid:
    """Parse a long-format aero CSV into an _AeroGrid.

    Raises ``ValueError`` on malformed input so the caller can fall back
    to ``_synthetic_aero`` cleanly. Comment lines (``# …``) and blank
    lines are skipped. Both header spellings are accepted so the same
    parser consumes legacy on-disk CSVs (``Cd, Cn, Cm``) and wizard
    uploads emitted by the browser parser (``CA, CN, CM``). The first
    two columns must be ``Mach`` and ``alpha_deg`` in either spelling.
    """
    if not csv_path.is_file():
        raise FileNotFoundError(f"aero CSV not found: {csv_path}")

    lines = _read_system_csv_lines(csv_path)

    header = [h.strip() for h in lines[0].split(",")]
    # J-R-CSV-ENV (2026-06-03) — Rule #32 entry-gate runs FIRST so an
    # Imperial-unit token in any header (Cd (lbf/sqin), Cn (slug-ft/s²),
    # etc.) surfaces with the diagnostic message that names the offending
    # token, not a downstream "wrong coefficient name" generic error.
    _csv_envelope.detect_imperial_units(header, str(csv_path))
    # Coefficient columns accept either historic spelling. Compare in
    # casefolded form so ``cD`` / ``ca`` / ``Cn`` all resolve consistently.
    if len(header) < 5:
        raise ValueError(
            f"{csv_path}: header must declare ≥ 5 columns "
            f"(Mach, alpha_deg, CA|Cd, CN|Cn, CM|Cm); got {header}"
        )
    axes = [header[0].strip(), header[1].strip()]
    coeffs = [header[2].strip().lower(), header[3].strip().lower(), header[4].strip().lower()]
    if axes[0] != "Mach" or axes[1] != "alpha_deg":
        raise ValueError(
            f"{csv_path}: first two columns must be 'Mach' and 'alpha_deg'; got {axes}"
        )
    if coeffs not in (["cd", "cn", "cm"], ["ca", "cn", "cm"]):
        raise ValueError(
            f"{csv_path}: coefficient columns must be 'Cd,Cn,Cm' or "
            f"'CA,CN,CM' (case-insensitive); got {header[2:5]}"
        )

    # The third coefficient is either Cd (legacy) or Cn (canonical
    # wizard upload). The 3rd / 4th / 5th coefficient names drive which
    # envelope validator each cell uses (Cn vs Cm vs Cd/CA share a
    # common range family — see ``_csv_envelope.kCsv{Cn,Cm,CdCa}{Min,Max}``).
    coeff_3rd_is_ca = coeffs[0] == "ca"

    points: Dict[Tuple[float, float], Tuple[float, float, float]] = {}
    # Row indexing: header is at line 1, comments stripped, so we lose
    # exact source line numbers. The line index `i + 2` matches the
    # data row's POSITION in the comment-stripped + non-blank stream,
    # which is what the operator sees when they open the file in an
    # editor with comments collapsed. Good enough for diagnostics.
    for i, ln in enumerate(lines[1:]):
        line_no = i + 2  # 1-based, header at 1
        parts = ln.split(",")
        if len(parts) < 5:
            raise ValueError(f"{csv_path}:{line_no}: short row {ln!r}")
        try:
            mach_raw = float(parts[0])
            alpha_raw = float(parts[1])
            cd_raw = float(parts[2])
            cn_raw = float(parts[3])
            cm_raw = float(parts[4])
        except ValueError as exc:
            raise ValueError(f"{csv_path}:{line_no}: non-numeric row {ln!r}: {exc}") from exc
        # Per-cell envelope validation (Rule #32). The validators combine
        # ``isfinite`` + the physical envelope bounds from
        # ``_csv_envelope.py``. They name the field + envelope so a typo
        # like ``Mach=111`` in a legacy catalog table surfaces with an
        # explicit ``[0, 25]`` message.
        mach = _csv_envelope.require_mach(mach_raw, str(csv_path), line_no)
        alpha = _csv_envelope.require_alpha_deg(alpha_raw, str(csv_path), line_no)
        cd_name = "CA" if coeff_3rd_is_ca else "Cd"
        cd_val = _csv_envelope.require_cd_ca(cd_name, cd_raw, str(csv_path), line_no)
        cn_val = _csv_envelope.require_cn(cn_raw, str(csv_path), line_no)
        cm_val = _csv_envelope.require_cm(cm_raw, str(csv_path), line_no)
        points[(mach, alpha)] = (cd_val, cn_val, cm_val)

    mach_axis = sorted({mach for (mach, _alpha) in points})
    alpha_axis = sorted({alpha for (_mach, alpha) in points})
    if len(mach_axis) < 2 or len(alpha_axis) < 2:
        raise ValueError(
            f"{csv_path}: need ≥ 2 unique Mach + ≥ 2 unique alpha; "
            f"got {len(mach_axis)} × {len(alpha_axis)}"
        )

    expected_pts = len(mach_axis) * len(alpha_axis)
    if len(points) != expected_pts:
        raise ValueError(
            f"{csv_path}: grid not rectangular (got {len(points)} points, "
            f"expected {expected_pts} = {len(mach_axis)} × {len(alpha_axis)})"
        )

    ca: List[float] = []
    cn: List[float] = []
    cm: List[float] = []
    for m in mach_axis:
        for a in alpha_axis:
            cd_v, cn_v, cm_v = points[(m, a)]
            ca.append(cd_v)
            cn.append(cn_v)
            cm.append(cm_v)

    return _AeroGrid(
        mach_axis=mach_axis,
        alpha_axis=alpha_axis,
        ca=ca,
        cn=cn,
        cm=cm,
        source=str(csv_path),
    )


# ---------------------------------------------------------------------------
# J-CATALOG-WIRE.1.DAMPING (2026-06-08) — Damping coefficient loader
# (Cmq, Cnq, Clp, +optional Clnr, Cyr).
#
# ROOT CAUSE this closes (CATALOG_RUNTIME_WIRE_PLAN.md §٢ Cat A): 38/38
# catalog rockets ship `damping_coeffs.csv` with real Mach×alpha grids,
# but the wizard `/api/runs` path never loaded them. The C++ pybind
# surface (`jihad_py_module.cpp:3026-3030`) already exposes
# `cmq`/`cnq`/`clp`/`clnr`/`cyr` as `std::optional<BoundedGridInterpolator>`
# fields; the gap is purely Python. Without this wire, every closed-loop
# Qabthah1 trajectory was tuned against a wrong plant
# (`CMq_default = -5.0` vs the real catalog grid spanning -5.9 to 0.0 —
# 12× span). Acceptance metrics (Rule #17 GM/PM) + Rule #87
# certification chain consumed the wrong plant.
#
# Format (5-col canonical, 7-col extended):
#
#     Mach,alpha_deg,Cmq,Cnq,Clp                          # 36 of 38 rockets
#     Mach,alpha_deg,Cmq,Cnq,Clp,Clnr,Cyr                 # extended format
#
# Per-cell envelope: ``require_damping`` (-200 to +200 per-rad — physically
# generous range per Nielsen ch.6 + Hoerner §15). Same fail-loud / clean
# fallback pattern as ``_load_aero_coeffs_csv``: on bad / missing CSV the
# caller silently drops to scalar defaults (Rule #13 — surfaced via the
# AeroSourceReport.damping_source field).
#
# Bit-exactness strategy (Rule #20): The 5 ctor kwargs default `None`, so
# any caller that doesn't pass a `damping_csv_path` (test fixtures,
# mission templates, direct construction) gets the C++ scalar defaults
# byte-for-byte identical to the pre-WIRE behaviour.
#
# @req SR-DSN-FLEET-FACTORY-WIRE-001 Rule #16 Rule #23
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _DampingGrid:
    """Parsed damping coefficient grid (Mach × alpha → Cmq, Cnq, Clp [+Clnr, Cyr])."""

    mach_axis: List[float]
    alpha_axis: List[float]
    cmq: List[float]  # row-major Mach-major × alpha
    cnq: List[float]
    clp: List[float]
    clnr: Optional[List[float]] = None  # 7-col extended only
    cyr: Optional[List[float]] = None  # 7-col extended only
    source: str = ""

    def has_extended(self) -> bool:
        return self.clnr is not None and self.cyr is not None


def _load_damping_coeffs_csv(csv_path: Path) -> _DampingGrid:
    """Parse a damping CSV into a ``_DampingGrid``.

    Accepts both 5-col canonical (``Mach,alpha_deg,Cmq,Cnq,Clp``) and 7-col
    extended (``Mach,alpha_deg,Cmq,Cnq,Clp,Clnr,Cyr``) headers. Case-
    insensitive coefficient column names so ``Cmq`` / ``cmq`` / ``CMQ`` all
    resolve consistently with the catalog's mixed-case files.

    Raises ``ValueError`` on malformed input so the caller can drop to the
    scalar-default fallback (Rule #13). Comment lines (``# …``) + blank
    lines are skipped. Grid completeness check (Mach × alpha rectangular)
    fails loud.
    """
    if not csv_path.is_file():
        raise FileNotFoundError(f"damping CSV not found: {csv_path}")

    lines = _read_system_csv_lines(csv_path)

    header = [h.strip() for h in lines[0].split(",")]
    _csv_envelope.detect_imperial_units(header, str(csv_path))

    if len(header) not in (5, 7):
        raise ValueError(
            f"{csv_path}: damping header must declare 5 columns "
            f"(Mach, alpha_deg, Cmq, Cnq, Clp) or 7 columns "
            f"(+Clnr, Cyr); got {len(header)} columns: {header}"
        )
    if header[0] != "Mach" or header[1] != "alpha_deg":
        raise ValueError(
            f"{csv_path}: first two columns must be 'Mach' and 'alpha_deg'; got {header[:2]}"
        )
    # Case-insensitive coefficient column names (catalog has Cmq/cmq/CMQ mix).
    coeffs_lower = [c.strip().lower() for c in header[2:]]
    expected_5 = ["cmq", "cnq", "clp"]
    expected_7 = ["cmq", "cnq", "clp", "clnr", "cyr"]
    expected = expected_5 if len(header) == 5 else expected_7
    if coeffs_lower != expected:
        raise ValueError(
            f"{csv_path}: coefficient columns must be {expected} "
            f"(case-insensitive); got {header[2:]}"
        )

    extended = len(header) == 7
    # Use a dict keyed by (mach, alpha) so we can detect grid non-rectangularity
    # in a single pass (mirrors _load_aero_coeffs_csv pattern).
    points: Dict[
        Tuple[float, float],
        Tuple[float, float, float, Optional[float], Optional[float]],
    ] = {}
    for i, ln in enumerate(lines[1:]):
        line_no = i + 2
        parts = ln.split(",")
        if len(parts) < len(header):
            raise ValueError(
                f"{csv_path}:{line_no}: short row {ln!r} "
                f"(expected {len(header)} fields, got {len(parts)})"
            )
        try:
            mach_raw = float(parts[0])
            alpha_raw = float(parts[1])
            cmq_raw = float(parts[2])
            cnq_raw = float(parts[3])
            clp_raw = float(parts[4])
            clnr_raw: Optional[float] = float(parts[5]) if extended else None
            cyr_raw: Optional[float] = float(parts[6]) if extended else None
        except ValueError as exc:
            raise ValueError(f"{csv_path}:{line_no}: non-numeric row {ln!r}: {exc}") from exc

        mach = _csv_envelope.require_mach(mach_raw, str(csv_path), line_no)
        alpha = _csv_envelope.require_alpha_deg(alpha_raw, str(csv_path), line_no)
        cmq = _csv_envelope.require_damping("Cmq", cmq_raw, str(csv_path), line_no)
        cnq = _csv_envelope.require_damping("Cnq", cnq_raw, str(csv_path), line_no)
        clp = _csv_envelope.require_damping("Clp", clp_raw, str(csv_path), line_no)
        clnr = (
            _csv_envelope.require_damping("Clnr", clnr_raw, str(csv_path), line_no)
            if clnr_raw is not None
            else None
        )
        cyr = (
            _csv_envelope.require_damping("Cyr", cyr_raw, str(csv_path), line_no)
            if cyr_raw is not None
            else None
        )
        points[(mach, alpha)] = (cmq, cnq, clp, clnr, cyr)

    mach_axis = sorted({m for (m, _a) in points})
    alpha_axis = sorted({a for (_m, a) in points})
    if len(mach_axis) < 2 or len(alpha_axis) < 2:
        raise ValueError(
            f"{csv_path}: need ≥ 2 unique Mach + ≥ 2 unique alpha; "
            f"got {len(mach_axis)} × {len(alpha_axis)}"
        )
    expected_pts = len(mach_axis) * len(alpha_axis)
    if len(points) != expected_pts:
        raise ValueError(
            f"{csv_path}: grid not rectangular (got {len(points)} points, "
            f"expected {expected_pts} = {len(mach_axis)} × {len(alpha_axis)})"
        )

    cmq_flat: List[float] = []
    cnq_flat: List[float] = []
    clp_flat: List[float] = []
    clnr_flat: Optional[List[float]] = [] if extended else None
    cyr_flat: Optional[List[float]] = [] if extended else None
    for m in mach_axis:
        for a in alpha_axis:
            cmq_v, cnq_v, clp_v, clnr_v, cyr_v = points[(m, a)]
            cmq_flat.append(cmq_v)
            cnq_flat.append(cnq_v)
            clp_flat.append(clp_v)
            if extended:
                # extended ⇒ Clnr + Cyr are guaranteed populated by the loop above.
                clnr_flat.append(float(clnr_v))  # type: ignore[union-attr]
                cyr_flat.append(float(cyr_v))  # type: ignore[union-attr]

    return _DampingGrid(
        mach_axis=mach_axis,
        alpha_axis=alpha_axis,
        cmq=cmq_flat,
        cnq=cnq_flat,
        clp=clp_flat,
        clnr=clnr_flat,
        cyr=cyr_flat,
        source=str(csv_path),
    )


# ---------------------------------------------------------------------------
# J-CATALOG-WIRE.3.ROLL-AERO (2026-06-08) — Roll aerodynamics loader
# (Cll_body(Mach, alpha, def_roll) — 3-D table).
#
# ROOT CAUSE this closes (CATALOG_RUNTIME_WIRE_PLAN.md §٢ Cat A row 3):
# 38/38 catalog rockets ship `roll_aero_coeffs.csv` with a 3-D
# (Mach × alpha × def_roll) rolling-moment grid; the wizard `/api/runs`
# path never loaded it. The C++ `AerodynamicsConfig.cll_roll` is an
# `std::optional<BoundedGridInterpolator>` field already exposed via
# pybind (`jihad_py_module.cpp:3034`); the consumption path is
# `aerodynamics.cpp:389-390` (`get_roll_moment_coeff(mach, alpha,
# def_roll) → cll_roll(mach, alpha, def_roll)`). Without this wire,
# every roll-controlled rocket saw `Cll_body=0` from the runtime ⇒ no
# aerodynamic roll moment from roll fins ⇒ the roll axis was
# effectively unpowered.
#
# Format (consistent across all 38 catalog rockets after comments are
# stripped — verified by the J-CATALOG-WIRE.0 audit grep):
#
#     # comments...
#     Mach,alpha_deg,def_roll,Cll_body
#     0.1,0,-15,-0.074625
#     0.1,0,-5,-0.024875
#     0.1,0,0,0.0
#     0.1,0,5,0.024875
#     0.1,0,15,0.074625
#     0.1,2,-15,-0.074425
#     ...
#
# Per-cell envelope: ``require_cll`` (-20 to +20 per-rad — Nielsen ch.5
# typical range). Same fail-loud / clean fallback pattern as the damping
# loader: on bad / missing CSV the caller silently drops to the no-roll
# path (Rule #20 bit-exact for direct-construction callers via the
# `cll_roll=None` ctor default — matches the pre-J-CATALOG-WIRE.3 path).
#
# @req SR-DSN-FLEET-FACTORY-WIRE-003 Rule #16 Rule #23
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _RollAeroGrid:
    """Parsed 3-D body-axis roll grid (Mach × alpha × def_roll → Cll_body)."""

    mach_axis: List[float]
    alpha_axis_deg: List[float]
    def_roll_axis_deg: List[float]
    # Row-major flattened: index = ((i_mach × n_alpha) + i_alpha) × n_def_roll + i_def_roll
    cll: List[float]
    source: str = ""


def _load_roll_aero_csv(csv_path: Path) -> _RollAeroGrid:
    """Parse a 3-D ``roll_aero_coeffs.csv`` into a ``_RollAeroGrid``.

    Header schema (consistent across the 38-rocket catalog):
        ``Mach,alpha_deg,def_roll,Cll_body``

    Per-cell envelope validation (Rule #32) + grid completeness check
    (Mach × alpha × def_roll rectangular). Fail-loud ``ValueError`` on
    any malformed input so the caller drops cleanly to the no-roll
    fallback (Rule #13).
    """
    if not csv_path.is_file():
        raise FileNotFoundError(f"roll aero CSV not found: {csv_path}")

    lines = _read_system_csv_lines(csv_path)

    header = [h.strip() for h in lines[0].split(",")]
    _csv_envelope.detect_imperial_units(header, str(csv_path))

    if len(header) != 4:
        raise ValueError(
            f"{csv_path}: roll aero header must declare exactly 4 columns "
            f"(Mach, alpha_deg, def_roll, Cll_body in any order); got "
            f"{len(header)} columns: {header}"
        )

    # Resolve axis columns by NAME (case-insensitive, alias-tolerant) instead
    # of position — 3 catalog rockets (warhead_ZO, tail_Ge, tail_Gehad1)
    # ship the columns in ``Mach, delta_roll, alpha_deg, Cll_body`` order
    # instead of the more common ``Mach, alpha_deg, def_roll, Cll_body``.
    # Both orders are physically equivalent; only the column index
    # mapping changes.
    _mach_aliases = {"mach"}
    _alpha_aliases = {"alpha_deg", "alpha"}
    _def_roll_aliases = {"def_roll", "def_roll_deg", "delta_roll", "delta_roll_deg"}
    # The coefficient column is deliberately NOT alias-tolerant. ``Cll_body``
    # is the canonical physical meaning; accepting ``Cll`` would admit source
    # intermediates such as Raj v4 ``cllda`` without their required
    # conversion and silently reverse the plant.
    _cll_body_names = {"cll_body"}

    col_idx: Dict[str, int] = {}
    for i, name in enumerate(header):
        low = name.strip().lower()
        if low in _mach_aliases:
            col_idx.setdefault("mach", i)
        elif low in _alpha_aliases:
            col_idx.setdefault("alpha", i)
        elif low in _def_roll_aliases:
            col_idx.setdefault("def_roll", i)
        elif low in _cll_body_names:
            col_idx.setdefault("cll", i)

    missing = [n for n in ("mach", "alpha", "def_roll", "cll") if n not in col_idx]
    if missing:
        raise ValueError(
            f"{csv_path}: header missing required columns {missing} "
            f"(header was {header}). Need Mach + alpha_deg + def_roll "
            f"(or delta_roll) + Cll_body in any order. Legacy Cll is rejected."
        )

    i_mach = col_idx["mach"]
    i_alpha = col_idx["alpha"]
    i_def_roll = col_idx["def_roll"]
    i_cll = col_idx["cll"]

    # Bucket by (mach, alpha, def_roll) → Cll_body, then validate rectangularity.
    points: Dict[Tuple[float, float, float], float] = {}
    for i, ln in enumerate(lines[1:]):
        line_no = i + 2
        parts = ln.split(",")
        if len(parts) < 4:
            raise ValueError(f"{csv_path}:{line_no}: short row {ln!r} (need ≥ 4 cols)")
        try:
            mach_raw = float(parts[i_mach])
            alpha_raw = float(parts[i_alpha])
            def_roll_raw = float(parts[i_def_roll])
            cll_raw = float(parts[i_cll])
        except ValueError as exc:
            raise ValueError(f"{csv_path}:{line_no}: non-numeric row {ln!r}: {exc}") from exc

        mach = _csv_envelope.require_mach(mach_raw, str(csv_path), line_no)
        alpha = _csv_envelope.require_alpha_deg(alpha_raw, str(csv_path), line_no)
        def_roll = _csv_envelope.require_deflection_deg(
            "def_roll", def_roll_raw, str(csv_path), line_no
        )
        cll = _csv_envelope.require_cll(cll_raw, str(csv_path), line_no)
        key = (mach, alpha, def_roll)
        if key in points:
            raise ValueError(
                f"{csv_path}:{line_no}: duplicate (mach, alpha, def_roll) "
                f"key {key} — grid must be unique"
            )
        points[key] = cll

    mach_axis = sorted({m for (m, _a, _d) in points})
    alpha_axis = sorted({a for (_m, a, _d) in points})
    def_roll_axis = sorted({d for (_m, _a, d) in points})

    if len(mach_axis) < 2 or len(alpha_axis) < 2 or len(def_roll_axis) < 2:
        raise ValueError(
            f"{csv_path}: need ≥ 2 unique Mach + ≥ 2 unique alpha + "
            f"≥ 2 unique def_roll; got "
            f"{len(mach_axis)} × {len(alpha_axis)} × {len(def_roll_axis)}"
        )
    expected = len(mach_axis) * len(alpha_axis) * len(def_roll_axis)
    if len(points) != expected:
        raise ValueError(
            f"{csv_path}: grid not rectangular (got {len(points)} points, "
            f"expected {expected} = {len(mach_axis)} × {len(alpha_axis)} "
            f"× {len(def_roll_axis)})"
        )

    # Flatten row-major: Mach outermost, alpha middle, def_roll innermost
    # (matches the BoundedGridInterpolator 3-D layout expectation).
    cll_flat: List[float] = []
    for m in mach_axis:
        for a in alpha_axis:
            for d in def_roll_axis:
                cll_flat.append(points[(m, a, d)])

    return _RollAeroGrid(
        mach_axis=mach_axis,
        alpha_axis_deg=alpha_axis,
        def_roll_axis_deg=def_roll_axis,
        cll=cll_flat,
        source=str(csv_path),
    )


def _roll_ctrl_slope_per_rad(
    grid: "_RollAeroGrid",
) -> Optional[float]:
    """Signed DIRECT roll-control effectiveness slope ∂Cll_body/∂δ [1/rad].

    J-ROLL-ALLOC-WIRE (2026-07-03) — least-squares slope of the tabulated
    rolling-moment coefficient vs the roll-fin deflection over the POSITIVE
    branch of the (Mach × alpha × def_roll) grid, mirroring
    :func:`_fin_slopes_per_rad` / :func:`_fin_roll_hinge_slopes_per_rad`.

    This is the effectiveness the ``FinAllocator`` inverse-mixer must invert
    so a commanded body roll moment maps to a correct-signed, correct-scale
    fin deflection (``M_actual ≈ M_cmd``). Without it the allocator's
    ``cl_delta`` stays at the C++ default ``+1.0`` while the plant applies
    the real (often negative) Cll ⇒ sign-inverted, mis-scaled roll loop ⇒
    positive-feedback roll departure the instant the roll gains are active.

    Distinct from the cross-coupling ``Cl_d`` slope (pitch-deflection →
    roll, from ``fin_deflection_coeffs.csv``): this is the DIRECT roll
    authority from the ``roll_aero_coeffs.csv`` table.

    The plant queries the canonical body-axis table at ``|δ|`` and reapplies
    ``sign(δ)`` (aerodynamics.cpp). Therefore this helper returns the physical
    body-Cl slope over the δ>0 branch. Runtime has no source-semantics switch.
    Returns ``None`` when the grid carries no usable roll authority
    (all-zero / degenerate) so the caller keeps the no-roll path.
    """
    n_alpha = len(grid.alpha_axis_deg)
    n_def = len(grid.def_roll_axis_deg)
    sum_dd = 0.0
    sum_dcll = 0.0
    for i in range(len(grid.mach_axis)):
        for j in range(n_alpha):
            for k, d_deg in enumerate(grid.def_roll_axis_deg):
                if d_deg <= 0.0:
                    continue  # plant uses |δ|·sign(δ) ⇒ δ>0 branch defines slope
                d_rad = math.radians(d_deg)
                idx = (i * n_alpha + j) * n_def + k
                sum_dd += d_rad * d_rad
                sum_dcll += d_rad * grid.cll[idx]
    if sum_dd <= 0.0:
        return None
    slope = sum_dcll / sum_dd
    # Below ~1e-3 /rad the airframe has no meaningful roll authority; keep
    # the no-roll path (a near-zero cl_delta would blow up the inverse-mixer
    # via the EPS floor). Roll-authored airframes are O(1)-O(10) /rad.
    if abs(slope) < 1.0e-3:
        return None
    return slope


def roll_control_effectiveness_slope_from_catalog(
    catalog_yaml_path: Path,
) -> float:
    """Return signed ``dCll/d(def_roll)`` from one stage catalog.

    This is the fail-loud, parser-reusing boundary for consumers which need
    the physical control sign itself (not an interpolator with an optional
    fallback).  In particular, the fused-reserve controller bypasses the fin
    allocator, so it must apply the same sign carried by the plant's
    ``roll_aero_coeffs.csv`` table.  Deriving it here keeps the CSV schema,
    envelopes, and slope convention single-sourced with the plant loader.
    """
    aero_block = _read_aero_block(catalog_yaml_path)
    if not aero_block or "roll_aero_csv" not in aero_block:
        raise ValueError(
            f"{catalog_yaml_path}: fused roll control requires aero.roll_aero_csv"
        )
    csv_path = (catalog_yaml_path.parent / aero_block["roll_aero_csv"]).resolve()
    grid = _load_roll_aero_csv(csv_path)
    slope = _roll_ctrl_slope_per_rad(grid)
    if slope is None or not math.isfinite(slope) or slope == 0.0:
        raise ValueError(
            f"{csv_path}: fused roll control requires finite non-zero roll authority"
        )
    return slope


def pitch_yaw_control_effectiveness_slope_from_catalog(
    catalog_yaml_path: Path,
) -> float:
    """Return signed physical ``dCm/d(delta_pitch_or_yaw)`` for one stage.

    The fused-reserve core writes fin positions directly and therefore bypasses
    the normal moment allocator. Its command sign is derived from the SAME
    signed ``Cmd`` table consumed by the active :class:`AerodynamicsModel`.
    ``Cmd`` already includes the physical fin station and reference-axis sign;
    ``geometry.fin_location_kind`` must not flip it again.

    This is intentionally fail-loud. A missing table/location or zero/non-finite
    authority cannot safely be replaced by a guessed sign.
    """
    try:
        root = yaml.safe_load(catalog_yaml_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(
            f"{catalog_yaml_path}: cannot read fused pitch/yaw control authority"
        ) from exc
    if not isinstance(root, dict):
        raise ValueError(f"{catalog_yaml_path}: stage catalog must be a mapping")
    aero_block = _read_aero_block(catalog_yaml_path)
    if not aero_block or "fin_deflection_csv" not in aero_block:
        raise ValueError(
            f"{catalog_yaml_path}: fused pitch/yaw control requires "
            "aero.fin_deflection_csv"
        )
    csv_path = (
        catalog_yaml_path.parent / aero_block["fin_deflection_csv"]
    ).resolve()
    grid = _load_fin_deflection_coeffs_csv(csv_path)
    _cn_slope, raw_cm_slope = _fin_slopes_per_rad(grid)
    if not math.isfinite(raw_cm_slope) or raw_cm_slope == 0.0:
        raise ValueError(
            f"{csv_path}: fused pitch/yaw control requires finite non-zero "
            "Cmd authority"
        )
    return raw_cm_slope


@dataclass(frozen=True)
class _RollAeroResolveResult:
    """Resolved cll_roll 3-D interpolator + provenance."""

    cll_roll: Optional[Any]
    source: str  # "catalog" | "default_none"
    csv_path: Optional[str]
    grid_mach_count: int
    grid_alpha_count: int
    grid_def_roll_count: int
    # J-ROLL-ALLOC-WIRE — signed direct roll-control slope ∂Cll/∂def_roll
    # [1/rad] the FinAllocator must invert. None ⇒ no usable roll authority.
    ctrl_slope_per_rad: Optional[float] = None


def _resolve_roll_aero_interpolator(
    catalog_yaml_path: Optional[Path],
    override: Optional[_AeroCsvTextOverride] = None,
) -> _RollAeroResolveResult:
    """Resolve + build the cll_roll 3-D interpolator from the catalog.

    Returns ``cll_roll=None`` + ``source="default_none"`` only when no table
    is declared. A declared table is authoritative and therefore malformed
    headers/data fail loudly instead of degrading to a no-roll plant.
    """
    not_found = _RollAeroResolveResult(
        cll_roll=None,
        source="default_none",
        csv_path=None,
        grid_mach_count=0,
        grid_alpha_count=0,
        grid_def_roll_count=0,
    )
    aero_block = (
        _read_aero_block(catalog_yaml_path)
        if catalog_yaml_path is not None
        else None
    )
    if override is not None:
        csv_path = _materialize_aero_csv_override("roll_aero", override)
        grid = _load_roll_aero_csv(csv_path)
        interp = m13_py.aerodynamics.BoundedGridInterpolator(
            [list(grid.mach_axis), list(grid.alpha_axis_deg), list(grid.def_roll_axis_deg)],
            list(grid.cll),
        )
        return _RollAeroResolveResult(
            cll_roll=interp,
            source="override",
            csv_path=override.filename,
            grid_mach_count=len(grid.mach_axis),
            grid_alpha_count=len(grid.alpha_axis_deg),
            grid_def_roll_count=len(grid.def_roll_axis_deg),
            ctrl_slope_per_rad=_roll_ctrl_slope_per_rad(grid),
        )
    if catalog_yaml_path is None:
        return not_found
    if not aero_block or "roll_aero_csv" not in aero_block:
        return not_found
    csv_abs = (catalog_yaml_path.parent / aero_block["roll_aero_csv"]).resolve()
    grid = _load_roll_aero_csv(csv_abs)

    interp = m13_py.aerodynamics.BoundedGridInterpolator(
        [list(grid.mach_axis), list(grid.alpha_axis_deg), list(grid.def_roll_axis_deg)],
        list(grid.cll),
    )
    return _RollAeroResolveResult(
        cll_roll=interp,
        source="catalog",
        csv_path=str(csv_abs),
        grid_mach_count=len(grid.mach_axis),
        grid_alpha_count=len(grid.alpha_axis_deg),
        grid_def_roll_count=len(grid.def_roll_axis_deg),
        ctrl_slope_per_rad=_roll_ctrl_slope_per_rad(grid),
    )


# ---------------------------------------------------------------------------
# J-CATALOG-WIRE.4.CA-3D (2026-06-08) — Reynolds-aware axial-force loader
# (CA(Mach, alpha, Reynolds) — 3-D table; optional motor on/off pair).
#
# ROOT CAUSE this closes (CATALOG_RUNTIME_WIRE_PLAN.md §٢ Cat A row 4):
# 38/38 catalog rockets ship a 3-D Reynolds-aware ``CA(Mach, alpha,
# Reynolds)`` grid as ``ca_3d_coeffs_motor_on.csv`` + ``…motor_off.csv``;
# the wizard ``/api/runs`` path was hard-wiring ``ca_has_reynolds=False``
# in BOTH builders (line 2814 = synthetic_aero, line 2948 = catalog
# 2-D-CA fallback) ⇒ the Reynolds-aware tables NEVER reached the C++
# ``AerodynamicsConfig`` — the C++ side has full machinery for the
# 3-D ``ca`` + optional ``ca_motor_off`` pair (aerodynamics.hpp:78-101
# and aerodynamics.cpp's motor-on/off table switch), the pybind ctor
# already accepts ``ca_motor_off`` + ``ca_has_reynolds`` (verified —
# ``jihad_py_module.cpp::AerodynamicsModel``), and the legacy 2-D ``CA``
# from ``aero_coeffs.csv`` was being used regardless. The plume-on/off
# drag delta was being approximated by a scalar ``CA_motor_multiplier``
# instead of the real Reynolds-dependent table.
#
# Format (consistent across 37/38 catalog rockets — the 38th, ZO_n,
# is sparse and tracked separately):
#
#     # comments (optional)
#     Mach,alpha_deg,Reynolds,CA
#     0.1,0.0,10000,0.878
#     0.1,0.0,40000,0.614
#     ...
#
# Per-cell envelope: ``require_reynolds`` (10³ … 10⁸, Hoerner band) +
# ``require_ca`` (-0.5 … 5, transonic peaks ≤ ~2). Same fail-loud /
# clean fallback pattern as the damping + roll-aero loaders: on bad /
# missing CSV the caller silently drops to the legacy 2-D CA path
# (Rule #20 bit-exact for the original CA wire — the existing
# 2-D ``ca`` from ``aero_coeffs.csv`` remains the source of truth).
#
# @req SR-DSN-FLEET-FACTORY-WIRE-004 Rule #16 Rule #23
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _CaReGrid:
    """Parsed 3-D Reynolds-aware axial-force grid
    (Mach × alpha × Reynolds → CA)."""

    mach_axis: List[float]
    alpha_axis_deg: List[float]
    reynolds_axis: List[float]
    # Row-major flattened: index = ((i_mach × n_alpha) + i_alpha)
    #                             × n_reynolds + i_reynolds
    ca: List[float]
    source: str = ""


def _load_ca_3d_csv(csv_path: Path) -> _CaReGrid:
    """Parse a 3-D Reynolds-aware ``ca_3d_coeffs_motor_{on,off}.csv``.

    Header schema (canonical across the 38-rocket catalog):
        ``Mach,alpha_deg,Reynolds,CA``

    Per-cell envelope validation (Rule #32) + grid completeness check
    (Mach × alpha × Reynolds rectangular). Fail-loud ``ValueError`` on
    any malformed input so the caller drops cleanly to the legacy 2-D
    CA fallback (Rule #13).
    """
    if not csv_path.is_file():
        raise FileNotFoundError(f"CA 3-D CSV not found: {csv_path}")

    lines = _read_system_csv_lines(csv_path)

    header = [h.strip() for h in lines[0].split(",")]
    _csv_envelope.detect_imperial_units(header, str(csv_path))

    if len(header) != 4:
        raise ValueError(
            f"{csv_path}: CA-3D header must declare exactly 4 columns "
            f"(Mach, alpha_deg, Reynolds, CA in any order); got "
            f"{len(header)} columns: {header}"
        )

    # Resolve columns by NAME (case-insensitive, alias-tolerant) — same
    # tactic as the roll-aero loader so any column reordering in a
    # future catalog refresh doesn't silently strip the table.
    _mach_aliases = {"mach"}
    _alpha_aliases = {"alpha_deg", "alpha"}
    _re_aliases = {"reynolds", "reynolds_number", "re"}
    _ca_aliases = {"ca"}

    col_idx: Dict[str, int] = {}
    for i, name in enumerate(header):
        low = name.strip().lower()
        if low in _mach_aliases:
            col_idx.setdefault("mach", i)
        elif low in _alpha_aliases:
            col_idx.setdefault("alpha", i)
        elif low in _re_aliases:
            col_idx.setdefault("reynolds", i)
        elif low in _ca_aliases:
            col_idx.setdefault("ca", i)

    missing = [n for n in ("mach", "alpha", "reynolds", "ca") if n not in col_idx]
    if missing:
        raise ValueError(
            f"{csv_path}: header missing required columns {missing} (header was {header})."
        )

    i_mach = col_idx["mach"]
    i_alpha = col_idx["alpha"]
    i_re = col_idx["reynolds"]
    i_ca = col_idx["ca"]

    # Bucket by (mach, alpha, reynolds) → CA, then validate rectangularity.
    points: Dict[Tuple[float, float, float], float] = {}
    for i, ln in enumerate(lines[1:]):
        line_no = i + 2
        parts = ln.split(",")
        if len(parts) < 4:
            raise ValueError(f"{csv_path}:{line_no}: short row {ln!r} (need ≥ 4 cols)")
        try:
            mach_raw = float(parts[i_mach])
            alpha_raw = float(parts[i_alpha])
            re_raw = float(parts[i_re])
            ca_raw = float(parts[i_ca])
        except ValueError as exc:
            raise ValueError(f"{csv_path}:{line_no}: non-numeric row {ln!r}: {exc}") from exc

        mach = _csv_envelope.require_mach(mach_raw, str(csv_path), line_no)
        alpha = _csv_envelope.require_alpha_deg(alpha_raw, str(csv_path), line_no)
        reynolds = _csv_envelope.require_reynolds(re_raw, str(csv_path), line_no)
        # ``require_cd_ca`` covers both Cd + CA — they share envelope
        # bounds (transonic peaks bounded by Hoerner band).
        ca = _csv_envelope.require_cd_ca("CA", ca_raw, str(csv_path), line_no)
        key = (mach, alpha, reynolds)
        if key in points:
            raise ValueError(
                f"{csv_path}:{line_no}: duplicate (mach, alpha, reynolds) "
                f"key {key} — grid must be unique"
            )
        points[key] = ca

    mach_axis = sorted({m for (m, _a, _r) in points})
    alpha_axis = sorted({a for (_m, a, _r) in points})
    re_axis = sorted({r for (_m, _a, r) in points})

    if len(mach_axis) < 2 or len(alpha_axis) < 2 or len(re_axis) < 2:
        raise ValueError(
            f"{csv_path}: need ≥ 2 unique Mach + ≥ 2 unique alpha + "
            f"≥ 2 unique Reynolds; got "
            f"{len(mach_axis)} × {len(alpha_axis)} × {len(re_axis)}"
        )
    expected = len(mach_axis) * len(alpha_axis) * len(re_axis)
    if len(points) != expected:
        raise ValueError(
            f"{csv_path}: grid not rectangular (got {len(points)} points, "
            f"expected {expected} = {len(mach_axis)} × {len(alpha_axis)} "
            f"× {len(re_axis)})"
        )

    # Flatten row-major: Mach outermost, alpha middle, Reynolds innermost.
    ca_flat: List[float] = []
    for m in mach_axis:
        for a in alpha_axis:
            for r in re_axis:
                ca_flat.append(points[(m, a, r)])

    return _CaReGrid(
        mach_axis=mach_axis,
        alpha_axis_deg=alpha_axis,
        reynolds_axis=re_axis,
        ca=ca_flat,
        source=str(csv_path),
    )


@dataclass(frozen=True)
class _CaPairResolveResult:
    """Resolved 3-D motor on/off CA interpolators + provenance.

    The C++ side switches between ``ca`` and ``ca_motor_off`` based on
    the runtime ``motor_on`` flag (see ``aerodynamics.hpp:78-101``).
    Both interpolators MUST share the same (Mach, alpha, Reynolds) axes
    for the switch to be physically meaningful — the resolver enforces
    this. When only the motor-on CSV is present (rare), we treat the
    table as single-mode (no motor-off switch, equivalent to legacy
    single-table mode A).
    """

    ca_3d: Optional[Any]  # motor-on interpolator (or single-mode CA)
    ca_motor_off: Optional[Any]  # motor-off interpolator (None ⇒ single-mode)
    source: str  # "catalog_pair" | "catalog_motor_on_only" | "default_2d"
    motor_on_csv_path: Optional[str]
    motor_off_csv_path: Optional[str]
    grid_mach_count: int
    grid_alpha_count: int
    grid_reynolds_count: int


def _resolve_ca_3d_pair(
    catalog_yaml_path: Optional[Path],
    motor_on_override: Optional[_AeroCsvTextOverride] = None,
    motor_off_override: Optional[_AeroCsvTextOverride] = None,
) -> _CaPairResolveResult:
    """Resolve the motor-on/off CA 3-D pair from the catalog.

    Returns ``ca_3d=None`` + ``source="default_2d"`` when no usable pair
    is found — so the caller keeps the legacy 2-D CA path bit-exact
    (Rule #20). Never raises: any malformed file degrades to
    ``default_2d`` via the C++ ctor's existing 2-D CA fallback.

    When BOTH motor_on + motor_off tables are present and share the
    same Mach/alpha query axes, the result is ``source="catalog_pair"``
    and the C++ side runs in mode B (motor on/off switch,
    ``CA_motor_multiplier`` suppressed). The Reynolds axis may differ
    per table: the C++ model intersects the Reynolds bounds across the
    active tables, so a valid motor-off table must not become accepted
    dead data merely because its Reynolds sampling grid is different.
    When only motor_on is present, mode A (single-table) applies with
    the 3-D Reynolds-aware ``ca``.
    """
    not_found = _CaPairResolveResult(
        ca_3d=None,
        ca_motor_off=None,
        source="default_2d",
        motor_on_csv_path=None,
        motor_off_csv_path=None,
        grid_mach_count=0,
        grid_alpha_count=0,
        grid_reynolds_count=0,
    )
    if motor_off_override is not None and motor_on_override is None:
        raise ValueError(
            "ca_3d_motor_off override requires ca_3d_motor_on override; "
            "a motor-off table alone would be ignored by the runtime."
        )
    if motor_on_override is not None:
        on_abs = _materialize_aero_csv_override("ca_3d_motor_on", motor_on_override)
        on_grid = _load_ca_3d_csv(on_abs)
        on_interp = m13_py.aerodynamics.BoundedGridInterpolator(
            [list(on_grid.mach_axis), list(on_grid.alpha_axis_deg), list(on_grid.reynolds_axis)],
            list(on_grid.ca),
        )

        off_interp = None
        off_path = None
        source = "override_motor_on_only"
        if motor_off_override is not None:
            off_abs = _materialize_aero_csv_override("ca_3d_motor_off", motor_off_override)
            off_grid = _load_ca_3d_csv(off_abs)
            if (
                on_grid.mach_axis != off_grid.mach_axis
                or on_grid.alpha_axis_deg != off_grid.alpha_axis_deg
            ):
                raise ValueError(
                    "ca_3d motor_on/off overrides must share identical "
                    "Mach and alpha axes. Reynolds axes may differ; the "
                    "runtime intersects their valid ranges."
                )
            off_interp = m13_py.aerodynamics.BoundedGridInterpolator(
                [
                    list(off_grid.mach_axis),
                    list(off_grid.alpha_axis_deg),
                    list(off_grid.reynolds_axis),
                ],
                list(off_grid.ca),
            )
            off_path = motor_off_override.filename
            source = "override_pair"

        return _CaPairResolveResult(
            ca_3d=on_interp,
            ca_motor_off=off_interp,
            source=source,
            motor_on_csv_path=motor_on_override.filename,
            motor_off_csv_path=off_path,
            grid_mach_count=len(on_grid.mach_axis),
            grid_alpha_count=len(on_grid.alpha_axis_deg),
            grid_reynolds_count=len(on_grid.reynolds_axis),
        )
    if catalog_yaml_path is None:
        return not_found

    aero_block = _read_aero_block(catalog_yaml_path)
    if not aero_block:
        return not_found

    on_rel = aero_block.get("ca_3d_motor_on_csv")
    off_rel = aero_block.get("ca_3d_motor_off_csv")
    if on_rel is None:
        # No motor-on table ⇒ catalog doesn't declare a CA-3D wire ⇒
        # legacy 2-D CA from aero_coeffs.csv stays the source of truth.
        return not_found

    on_abs = (catalog_yaml_path.parent / on_rel).resolve()
    try:
        on_grid = _load_ca_3d_csv(on_abs)
    except (FileNotFoundError, ValueError):
        return not_found

    on_interp = m13_py.aerodynamics.BoundedGridInterpolator(
        [list(on_grid.mach_axis), list(on_grid.alpha_axis_deg), list(on_grid.reynolds_axis)],
        list(on_grid.ca),
    )

    off_interp = None
    off_path = None
    if off_rel is not None:
        off_abs = (catalog_yaml_path.parent / off_rel).resolve()
        try:
            off_grid = _load_ca_3d_csv(off_abs)
        except (FileNotFoundError, ValueError):
            # Motor-off failed: fall back to single-mode (motor_on only)
            # rather than degrading the whole pair. The C++ side handles
            # this via mode A (CA_motor_multiplier scales the single
            # table for plume-on effect).
            pass
        else:
            # Both tables loaded; they MUST share the query axes whose
            # semantics define motor switching (Mach + alpha). Reynolds
            # sampling may legitimately differ between plume-on and
            # plume-off CFD datasets; AerodynamicsModel intersects the
            # active Reynolds bounds so both interpolators remain in-range.
            if (
                on_grid.mach_axis == off_grid.mach_axis
                and on_grid.alpha_axis_deg == off_grid.alpha_axis_deg
            ):
                off_interp = m13_py.aerodynamics.BoundedGridInterpolator(
                    [
                        list(off_grid.mach_axis),
                        list(off_grid.alpha_axis_deg),
                        list(off_grid.reynolds_axis),
                    ],
                    list(off_grid.ca),
                )
                off_path = str(off_abs)
            # else: axes mismatch ⇒ silently drop motor_off, keep
            # motor_on as single-mode (the alternative is rejecting
            # the whole pair, which would needlessly strip a perfectly
            # valid motor_on table from the runtime).

    source = "catalog_pair" if off_interp is not None else "catalog_motor_on_only"
    return _CaPairResolveResult(
        ca_3d=on_interp,
        ca_motor_off=off_interp,
        source=source,
        motor_on_csv_path=str(on_abs),
        motor_off_csv_path=off_path,
        grid_mach_count=len(on_grid.mach_axis),
        grid_alpha_count=len(on_grid.alpha_axis_deg),
        grid_reynolds_count=len(on_grid.reynolds_axis),
    )


def _build_inline_multistage_stages(
    inline_stages: Tuple[Dict[str, object], ...],
    booster_props: "_rockets_mod._YamlProps",
    booster_thrust_points: List["_rockets_mod.ThrustCurvePoint"],
    booster_burn_time: float,
) -> List[StagePreset]:
    """J-R7.11.2 Phase C — Build per-stage ``StagePreset`` list from
    inline YAML metadata.

    Used by ``_build_preset_from_entry`` when the catalog discovered a
    rocket with 2+ inline ``stages: [...]`` entries but no
    ``stages/<id>/`` folder tree on disk (typical of every ``_lite``
    rocket: iskander_lite, sm6_lite, meteor_lite, javelin_lite,
    exocet_mm40_lite, asmp_lite, x43_lite).

    The root thrust curve is allocated to the first powered stage when an
    inline catalog has no independent per-stage curve loader. Logical event
    timing never partitions propulsion truth. Coast stages
    (``propellant=coast`` or ``mass_propellant_kg == 0``) always
    get an empty thrust curve regardless.

    Inertia / CG fall back to the booster's tensor scaled by the
    stage's mass fraction (slender-cylinder heuristic) — the exact
    per-stage CG/inertia authoring lives in Phase E. The ``role`` +
    ``separation_mode`` schema fields (derived from position + propellant
    kind) propagate to ``StagePreset`` automatically.

    @req SR-DSN-MULTISTAGE-LITE-INLINE-001
    """
    out: List[StagePreset] = []
    n = len(inline_stages)

    # Compute mass split + role-based has_motor decision.
    total_dry = sum(
        float((s.get("mass") or {}).get("mass_dry_kg", 0.0) if isinstance(s, dict) else 0.0)
        for s in inline_stages
    )
    total_prop = sum(
        float((s.get("mass") or {}).get("mass_propellant_kg", 0.0) if isinstance(s, dict) else 0.0)
        for s in inline_stages
    )

    cuts: List[float] = [0.0, booster_burn_time]
    while len(cuts) < n + 1:
        cuts.append(booster_burn_time)

    for idx, raw_stage in enumerate(inline_stages):
        stage = raw_stage if isinstance(raw_stage, dict) else {}
        stage_id = str(stage.get("stage_id", f"stage{idx + 1}"))
        propellant = str(stage.get("propellant", "solid"))
        mass_block = stage.get("mass") or {}
        if not isinstance(mass_block, dict):
            mass_block = {}
        mass_dry = float(mass_block.get("mass_dry_kg", 0.0))
        mass_prop = float(mass_block.get("mass_propellant_kg", 0.0))
        # Fallback when inline metadata omits per-stage masses: split
        # the booster mass evenly across stages (legacy ``_lite``
        # rockets without per-stage breakouts).
        if mass_dry <= 0.0:
            mass_dry = booster_props.mass_dry_kg / n
        if mass_prop < 0.0:
            mass_prop = 0.0

        is_coast = (propellant == "coast") or (mass_prop == 0.0)

        # Carve the thrust curve slice for this stage. Coast stages get
        # empty curves; powered stages get the rows between ``cuts[idx]``
        # and ``cuts[idx + 1]`` re-zeroed so the C++ PropulsionModel
        # sees a contiguous burn for this stage. Only the first powered stage
        # gets the root curve; canonical layouts load later curves separately.
        stage_times: List[float] = []
        stage_thrust: List[float] = []
        # J-FAULT.CAT5.MDOT-WIRE (2026-06-08) — carve the mdot slice
        # in lockstep with the thrust slice so the runtime mass model
        # sees the real fuel-burn profile per stage (parallel arrays
        # — same length, same time grid).
        stage_mdot: List[float] = []
        if not is_coast and idx < len(cuts) - 1:
            t_start, t_end = cuts[idx], cuts[idx + 1]
            if t_end > t_start:
                for p in booster_thrust_points:
                    if t_start <= p.t_s <= t_end:
                        stage_times.append(p.t_s - t_start)
                        stage_thrust.append(p.thrust_n)
                        stage_mdot.append(p.mdot_kg_s)
                # Ensure at least 2 points so the C++ interpolator
                # accepts the curve.
                if len(stage_times) < 2:
                    duration = max(t_end - t_start, 0.01)
                    stage_times = [0.0, duration]
                    stage_thrust = [0.0, 0.0]
                    stage_mdot = []  # empty ⇒ thrust-proportional fallback
                    is_coast = True  # Promote to coast if no real points landed
        # J-R7.11.2 — When a stage carries propellant mass but no thrust
        # curve was carved for it (typical of ``_lite`` rockets that
        # declare per-stage masses but provide only one root curve at
        # the booster's window), force-coast the stage instead of
        # raising C++ "StageProperties: burn_time must be positive when
        # motor has propellant". The propellant is jettisoned with the
        # stage at separation — the runtime treats it as inert mass.
        if not stage_times and mass_prop > 0.0:
            is_coast = True
            mass_prop = 0.0
        stage_burn = (stage_times[-1] - stage_times[0]) if stage_times else 0.0

        # Inertia / CG — scale booster tensor by stage mass fraction.
        mass_frac = mass_dry / total_dry if total_dry > 0 else 1.0 / n
        inertia_dry = tuple(c * mass_frac for c in booster_props.inertia_dry)
        inertia_full = tuple(c * mass_frac for c in booster_props.inertia_full)

        # Pull J-R7.11.1 v3 fields straight from inline metadata
        # (populated by the v3 catalog migrator).
        role = stage.get("role")
        sep_mode = stage.get("separation_mode")
        separation_device = stage.get("separation_device")
        # Rule #16 (2026-05-24) — per-stage axial length from inline
        # YAML metadata. None when the catalog omits it (legacy
        # `_lite` rockets without per-stage geometry). When present,
        # the runtime sees it via `StagePreset.length_m`; C++ post-
        # separation `L_ref` update wired in J-R7.31.8.
        inline_length_raw = stage.get("length_m")
        stage_geometry = stage.get("geometry")
        if not isinstance(stage_geometry, dict):
            stage_geometry = {}
        if stage_geometry.get("length_m") is not None:
            inline_length_raw = stage_geometry.get("length_m")
        inline_length_m = (
            float(inline_length_raw)
            if isinstance(inline_length_raw, (int, float)) and inline_length_raw > 0
            else None
        )
        out.append(
            StagePreset(
                name=stage_id,
                mass_dry=mass_dry,
                mass_propellant=mass_prop,
                burn_time_s=stage_burn,
                thrust_times_s=stage_times,
                thrust_profile_n=stage_thrust,
                # J-FAULT.CAT5.MDOT-WIRE — carry the carved mdot
                # slice through to the runtime PropulsionModel.
                mdot_profile_kg_s=stage_mdot,
                inertia_dry=inertia_dry,
                inertia_full=inertia_full,
                xcg_dry=booster_props.cg_x_m * mass_frac if mass_frac > 0 else booster_props.cg_x_m,
                xcg_full=booster_props.cg_x_m * mass_frac
                if mass_frac > 0
                else booster_props.cg_x_m,
                xcg_full_nominal_catalog=(
                    booster_props.cg_x_m * mass_frac if mass_frac > 0 else booster_props.cg_x_m
                ),
                moment_reference_point_m=booster_props.moment_reference_point_m,
                moment_reference_semantics=booster_props.moment_reference_semantics,
                damping_units=booster_props.damping_units,
                damping_rate_reference=booster_props.damping_rate_reference,
                low_mach_policy=booster_props.low_mach_policy,
                static_alpha_policy=booster_props.static_alpha_policy,
                sideslip_angle_policy=booster_props.sideslip_angle_policy,
                force_application_policy=booster_props.force_application_policy,
                ca_angle_policy=booster_props.ca_angle_policy,
                ca_reynolds_coordinate=booster_props.ca_reynolds_coordinate,
                reference_area_m2=booster_props.ref_area_m2,
                reference_diameter_m=booster_props.aero_reference_diameter_m,
                body_diameter_m=booster_props.ref_diameter_m,
                wall_thickness_m=(
                    float(stage_geometry.get("wall_thickness_m"))
                    if isinstance(
                        stage_geometry.get("wall_thickness_m"), (int, float)
                    )
                    and float(stage_geometry.get("wall_thickness_m")) > 0.0
                    else 0.0
                ),
                has_motor=(not is_coast) and (mass_prop > 0.0),
                separation_trigger="Burnout",
                fin_location=(
                    str(stage_geometry.get("fin_location_kind"))
                    if stage_geometry.get("fin_location_kind") in ("tail", "canard", "both")
                    else None
                ),
                fin_count=(
                    int(stage_geometry.get("fin_count"))
                    if isinstance(stage_geometry.get("fin_count"), int)
                    and 2 <= int(stage_geometry.get("fin_count")) <= 8
                    else None
                ),
                fin_config=(
                    str(stage_geometry.get("fin_config_type"))
                    if stage_geometry.get("fin_config_type") in ("X", "+")
                    else None
                ),
                fin_set_id=(
                    str(stage_geometry.get("fin_set_id"))
                    if isinstance(stage_geometry.get("fin_set_id"), str)
                    and bool(str(stage_geometry.get("fin_set_id")).strip())
                    else None
                ),
                role=str(role) if isinstance(role, str) else None,
                separation_mode=str(sep_mode) if isinstance(sep_mode, str) else None,
                ignition_delay_s=None,
                separation_device=(
                    dict(separation_device)
                    if isinstance(separation_device, dict)
                    else None
                ),
                length_m=inline_length_m,
            )
        )
    # Touch unused param for future stage-mass override (Phase E).
    _ = total_prop
    return out


def _stage_preset_from_paths(
    stage_paths: "_rockets_mod._StagePaths",
    *,
    is_final: bool,
) -> StagePreset:
    """J-R7.7.5.15 — Adapter: one ``_StagePaths`` → one ``StagePreset``.

    Mirrors ``_build_preset_from_entry`` but per-stage. The mass-weighted
    CG fallback rules match the booster path so single-stage and
    multi-stage rockets parse identically.

    ``is_final=True`` means this is the last stage in the rocket; its
    ``separation_trigger`` is still ``Burnout`` for symmetry but the C++
    ``MassPropertiesModel::execute_separation`` short-circuits when
    ``current_stage_idx_ >= num_stages() - 1``, so the value is inert
    on the final stage.

    Also reads physical role and separation mode from the
    per-stage YAML's ``stages: [main]`` entry. Without this the
    canonical-layout path lost the operator's intent that the inline
    path used to preserve via ``_build_inline_multistage_stages``.
    Phase G _lite migration revealed this gap when iskander_lite's
    ``role=boost`` regressed to ``None`` post-migration.
    """
    props = _rockets_mod._load_yaml(stage_paths.yaml_path)
    # Shared REST/runtime adapter: explicit zero-propellant coast stages may
    # omit a thrust file and become an empty, zero-impulse curve. Powered
    # stages remain strict and fail loud when their curve is absent.
    points, burn_time, _peak, _impulse = _rockets_mod._load_stage_thrust_curve(stage_paths)

    xcg_dry = props.cg_x_m
    xcg_full = _read_full_cg_x(stage_paths.yaml_path, fallback_dry_cg_x_m=xcg_dry)

    has_motor = any(p.thrust_n > 0.0 for p in points) or props.mass_propellant_kg > 0.0

    # J-R7.11.x Phase G — Read v3 schema fields from the per-stage YAML.
    # The per-stage YAML has a `stages: [{ stage_id: main, role: ..., ...}]`
    # entry where the v3 fields live. Defaults all to None / Burnout
    # so single-stage rockets without these fields keep bit-exact.
    role = None
    separation_mode = None
    ignition_delay_s = None
    sep_trigger = "Burnout"
    # J-PROP.NOZZLE-EXIT — explicit nozzle exit area authored under the
    # stage's propulsion block (``solid``/``liquid``). 0.0 ⇒ no altitude
    # correction (legacy bit-exact). Flows to ``_build_propulsion``.
    nozzle_exit_area_m2 = 0.0
    nozzle_exit_pressure_pa = None
    nozzle_station_from_nose_m = 0.0
    fin_location = None
    fin_count = None
    fin_config = None
    fin_set_id = None
    try:
        import yaml as _yaml  # local import — avoid hard dep at module level

        with open(stage_paths.yaml_path, "r", encoding="utf-8") as _fh:
            raw = _yaml.safe_load(_fh) or {}
        stages_list = raw.get("stages")
        geometry = raw.get("geometry")
        if isinstance(geometry, dict):
            raw_fin_location = geometry.get("fin_location_kind")
            if raw_fin_location in ("tail", "canard", "both"):
                fin_location = str(raw_fin_location)
            raw_fin_count = geometry.get("fin_count")
            if isinstance(raw_fin_count, int) and 2 <= raw_fin_count <= 8:
                fin_count = raw_fin_count
            raw_fin_config = geometry.get("fin_config_type")
            if raw_fin_config in ("X", "+"):
                fin_config = str(raw_fin_config)
            raw_fin_set_id = geometry.get("fin_set_id")
            if isinstance(raw_fin_set_id, str) and raw_fin_set_id.strip():
                fin_set_id = raw_fin_set_id
        if isinstance(stages_list, list) and stages_list:
            main_entry = stages_list[0]
            if isinstance(main_entry, dict):
                prop_block = (
                    main_entry.get("solid")
                    or main_entry.get("liquid")
                    or main_entry.get("hybrid")
                    or {}
                )
                if isinstance(prop_block, dict):
                    nea = prop_block.get("nozzle_exit_area_m2")
                    if isinstance(nea, (int, float)) and float(nea) > 0.0:
                        nozzle_exit_area_m2 = float(nea)
                    nep = prop_block.get("nozzle_exit_pressure_pa")
                    if isinstance(nep, (int, float)) and float(nep) > 0.0:
                        nozzle_exit_pressure_pa = float(nep)
                    # J-MC.15.THRUST-MOMENT-ARM — nozzle station from catalog
                    _ns = prop_block.get("nozzle_exit_station_from_nose_m")
                    if isinstance(_ns, (int, float)) and float(_ns) > 0.0:
                        nozzle_station_from_nose_m = float(_ns)
                r = main_entry.get("role")
                if isinstance(r, str):
                    role = r
                sm = main_entry.get("separation_mode")
                if isinstance(sm, str):
                    separation_mode = sm
    except Exception:
        # Defensive — if YAML re-parse fails, we still build a working
        # StagePreset from the props loaded above. Worst case is the
        # v3 fields stay None (pre-Phase-G fallback).
        logger.exception("stage preset load failed")

    return StagePreset(
        name=stage_paths.stage_id,
        mass_dry=props.mass_dry_kg,
        mass_propellant=props.mass_propellant_kg,
        burn_time_s=burn_time,
        thrust_times_s=[p.t_s for p in points],
        thrust_profile_n=[p.thrust_n for p in points],
        # J-FAULT.CAT5.MDOT-WIRE — third column from the catalog
        # thrust_curve.csv (every file already supplies it; the parser
        # accepts any of {mdot_kg_s, mass_flow_kg_s, mdot [kg/s]} as
        # the column-2 alias).
        mdot_profile_kg_s=[p.mdot_kg_s for p in points],
        nozzle_exit_area_m2=nozzle_exit_area_m2,
        nozzle_exit_pressure_pa=nozzle_exit_pressure_pa,
        nozzle_station_from_nose_m=nozzle_station_from_nose_m,
        inertia_dry=props.inertia_dry,
        inertia_full=props.inertia_full,
        xcg_dry=xcg_dry,
        xcg_full=xcg_full,
        # J-MASS-REACH (2026-06-22) — snapshot the catalog design CG
        # BEFORE any operator override can mutate ``xcg_full``. The
        # aero builder reads this field to anchor
        # ``moment_reference_point`` so the operator's
        # ``mass_override.cg_x_m`` shifts ``cg_position`` (via
        # ``MassPropertiesModel::get_cg_location(t)`` reading the
        # overridden ``xcg_full``) while the reference stays put —
        # firing the pitching/yawing-moment transfer on override +
        # keeping nominal runs byte-identical (Rule #20).
        xcg_full_nominal_catalog=float(xcg_full),
        moment_reference_point_m=props.moment_reference_point_m,
        moment_reference_semantics=props.moment_reference_semantics,
        damping_units=props.damping_units,
        damping_rate_reference=props.damping_rate_reference,
        low_mach_policy=props.low_mach_policy,
        static_alpha_policy=props.static_alpha_policy,
        sideslip_angle_policy=props.sideslip_angle_policy,
        force_application_policy=props.force_application_policy,
        ca_angle_policy=props.ca_angle_policy,
        ca_reynolds_coordinate=props.ca_reynolds_coordinate,
        inertia_interpolation=props.inertia_interpolation,
        use_inertia_derivative=props.use_inertia_derivative,
        reference_area_m2=float(props.ref_area_m2),
        reference_diameter_m=float(props.aero_reference_diameter_m),
        body_diameter_m=float(props.ref_diameter_m),
        wall_thickness_m=float(
            getattr(props, "wall_thickness_m", 0.0) or 0.0
        ),
        has_motor=has_motor,
        separation_trigger=sep_trigger,
        fin_location=fin_location,
        fin_count=fin_count,
        fin_config=fin_config,
        fin_set_id=fin_set_id,
        role=role,
        separation_mode=separation_mode,
        ignition_delay_s=ignition_delay_s,
        # Rule #16 (2026-05-24) — per-stage axial length from the
        # canonical `stages/<id>/rocket_properties.yaml`'s
        # `geometry.length_m`. Multi-stage catalog rockets (ZO_n,
        # Falcon9 etc.) carry this verbatim now; the run pipeline can
        # see the stack layout. C++ post-separation `L_ref` wired in J-R7.31.8.
        length_m=float(props.ref_length_m) if props.ref_length_m > 0 else None,
    )


def _build_preset_from_entry(
    name: str,
    entry: "_rockets_mod._RocketCatalogEntry",
) -> RocketPreset:
    """Adapter — turn one fleet rocket on disk into a ``RocketPreset``.

    The booster stage drives the rocket-level scalars (mass / thrust /
    inertia / CG) so legacy callers that read ``preset.mass_dry`` keep
    working bit-exactly. **Every** physical stage on disk is also loaded
    into ``preset.stages`` so the multi-stage runtime path
    (``_mass_properties`` + ``_build_propulsion`` concatenation) sees
    the full vehicle stack.

    Pre-J-R7.7.5.15 only the booster was loaded; the second stage's
    ``rocket_properties.yaml`` + ``thrust_curve.csv`` were silently
    dropped, which is the F12 fault class that Rule #16 guards against.
    """
    booster = entry.booster
    booster_props = _rockets_mod._load_yaml(booster.yaml_path)
    # A folder-based multi-stage catalog may carry two different identities:
    # ``stages/booster`` describes the propulsion stage, while the root YAML
    # describes the intact launch vehicle.  Rocket-level aero/reference
    # scalars must come from the latter.  Falling back to the booster is kept
    # only for legacy flat layouts that genuinely have no aggregate YAML.
    vehicle_yaml_path = entry.rocket_dir / "rocket_properties.yaml"
    if entry.is_multi_stage and vehicle_yaml_path.is_file():
        props = _rockets_mod._load_yaml(vehicle_yaml_path)
    else:
        vehicle_yaml_path = booster.yaml_path
        props = booster_props
    # J-AIR.1.1 (G2) — derive the unpowered-glide signal from intrinsic physics
    # (Rule #37): zero propellant OR a sub-propulsive Isp ⇒ a legitimately
    # unpowered airframe whose all-zero thrust curve must be admitted (not
    # silently dropped). A powered rocket keeps the strict reject so a corrupt
    # thrust curve still fails loud (Rule #13/#36).
    _allow_zero_thrust = _vehicle_declares_unpowered(
        booster.yaml_path, booster_props.mass_propellant_kg
    )
    points, burn_time, peak_thrust, total_impulse = _rockets_mod._load_thrust_curve(
        booster.thrust_path, allow_zero_thrust=_allow_zero_thrust
    )

    # Reference geometry comes from the catalog parser.  The parser preserves
    # an authored ref_area_m2 and only derives the circular area when the field
    # is absent, so calibrated stage conventions survive into the runtime.
    geometry_diameter = props.ref_diameter_m
    reference_diameter = props.aero_reference_diameter_m
    s_ref = props.ref_area_m2

    # Mass-weighted CG when both axial components are available.
    xcg_dry = props.cg_x_m
    xcg_full = _read_full_cg_x(vehicle_yaml_path, fallback_dry_cg_x_m=xcg_dry)

    glow_kg = props.mass_dry_kg + props.mass_propellant_kg
    description = (
        f"{glow_kg:.1f} kg GLOW · {peak_thrust:.0f} N peak · "
        f"{burn_time:.2f} s burn · impulse {total_impulse:.0f} N·s"
    )
    if entry.is_multi_stage:
        description += f" · multi-stage ({len(entry.stages)})"

    # J-R7.7.5.15 — Build the full per-stage list. For single-stage
    # rockets ``entry.stages`` is a 1-tuple containing the booster, so
    # the resulting ``stages`` list has length 1 and the C++ guard keeps
    # the runtime bit-exact. Bad stage YAMLs raise all the way through the
    # registry: a malformed canonical catalog must disable the Fleet run
    # loudly, never shrink the matrix behind the operator's back.
    stages_list: List[StagePreset] = []
    if entry.inline_stages_metadata:
        # J-R7.11.2 Phase C — Inline-multi-stage path (``_lite`` rockets).
        # The catalog detected 2+ inline stages in the root YAML but no
        # ``stages/<id>/`` folder tree (no per-stage CSVs on disk).
        # Build ``preset.stages`` from the inline metadata: split the
        # booster's mass + thrust curve across the inline entries using
        # ``mass.mass_dry_kg`` + ``mass.mass_propellant_kg`` per stage,
        # while logical boundary timing remains GNC authority.
        stages_list = _build_inline_multistage_stages(
            entry.inline_stages_metadata, props, points, burn_time
        )
        if len(stages_list) >= 2:
            description += f" · multi-stage inline ({len(stages_list)})"
    else:
        for idx, stage_paths in enumerate(entry.stages):
            stages_list.append(
                _stage_preset_from_paths(
                    stage_paths,
                    is_final=(idx == len(entry.stages) - 1),
                )
            )
        # Canonical folder layouts keep propulsion/aero tables in
        # stages/<id>/, while the root YAML remains the authoritative
        # configuration list. Separation hardware is a relationship between
        # two configurations, so it is authored on the root stage row and
        # overlaid here. Without this explicit bridge the UI/fork could see
        # the device while the native preset silently lost it.
        root_doc = yaml.safe_load(
            vehicle_yaml_path.read_text(encoding="utf-8")
        ) or {}
        root_stages = root_doc.get("stages")
        if isinstance(root_stages, list):
            for idx, raw_stage in enumerate(root_stages):
                if idx >= len(stages_list) or not isinstance(raw_stage, dict):
                    continue
                raw_device = raw_stage.get("separation_device")
                if raw_device is None:
                    continue
                if idx >= len(stages_list) - 1:
                    raise ValueError(
                        f"{name}: separation_device is invalid on final stage "
                        f"{idx + 1}"
                    )
                if not isinstance(raw_device, dict):
                    raise ValueError(
                        f"{name}: separation_device must be an object"
                    )
                stages_list[idx] = dataclasses.replace(
                    stages_list[idx],
                    separation_device=dict(raw_device),
                )

    # The manifest declares whether records are additive physical stages or
    # mutually-exclusive complete configurations. Record count has no semantic
    # authority. Only snapshot manifests replace slot zero with the root's
    # intact-vehicle anchor.
    stage_mass_semantics = props.stage_mass_semantics
    if uses_configuration_snapshots(stage_mass_semantics):
        if not stages_list:
            raise ValueError(f"{name}: two-stage configuration has no stage records")
        stages_list[0] = dataclasses.replace(
            stages_list[0],
            mass_dry=props.mass_dry_kg,
            mass_propellant=props.mass_propellant_kg,
            inertia_dry=props.inertia_dry,
            inertia_full=props.inertia_full,
            xcg_dry=xcg_dry,
            xcg_full=xcg_full,
            xcg_full_nominal_catalog=xcg_full,
            moment_reference_point_m=props.moment_reference_point_m,
            damping_units=props.damping_units,
            damping_rate_reference=props.damping_rate_reference,
            low_mach_policy=props.low_mach_policy,
            static_alpha_policy=props.static_alpha_policy,
            sideslip_angle_policy=props.sideslip_angle_policy,
            force_application_policy=props.force_application_policy,
            ca_angle_policy=props.ca_angle_policy,
            ca_reynolds_coordinate=props.ca_reynolds_coordinate,
            inertia_interpolation=props.inertia_interpolation,
            use_inertia_derivative=props.use_inertia_derivative,
            reference_area_m2=s_ref,
            reference_diameter_m=reference_diameter,
            body_diameter_m=geometry_diameter,
            wall_thickness_m=float(
                getattr(props, "wall_thickness_m", 0.0) or 0.0
            ),
            length_m=props.ref_length_m,
        )

    # J-AIR.1.1 (G2) — unpowered when zero / sub-propulsive propellant AND no
    # positive thrust sample anywhere in the stack (derived, Rule #37).
    is_unpowered = (
        _allow_zero_thrust
        and peak_thrust <= 0.0
        and not any(t > 0.0 for s in stages_list for t in s.thrust_profile_n)
    )
    if uses_configuration_snapshots(stage_mass_semantics):
        rocket_mass_dry = stages_list[0].mass_dry
        rocket_mass_prop = stages_list[0].mass_propellant
    else:
        rocket_mass_dry = sum(stage.mass_dry for stage in stages_list)
        rocket_mass_prop = sum(stage.mass_propellant for stage in stages_list)
    if is_unpowered:
        # The airframe burns nothing — fold any token "propellant" (a schema
        # workaround, e.g. spice_lite's 10 kg) into dry mass so the vehicle is
        # physically consistent (mass conserved, zero burnable propellant) and
        # the C++ MassPropertiesModel invariant "burn_time > 0 when propellant
        # > 0" holds for a glider (Rule #15 root-cause). Mirrors dart_lite,
        # which already declares mass_propellant_kg = 0.
        rocket_mass_dry = props.mass_dry_kg + props.mass_propellant_kg
        rocket_mass_prop = 0.0
        stages_list = [
            dataclasses.replace(
                s,
                mass_dry=s.mass_dry + s.mass_propellant,
                mass_propellant=0.0,
                burn_time_s=0.0,
                has_motor=False,
            )
            for s in stages_list
        ]

    return RocketPreset(
        name=name,
        description=description,
        mass_dry=rocket_mass_dry,
        mass_propellant=rocket_mass_prop,
        burn_time_s=burn_time,
        thrust_times_s=[p.t_s for p in points],
        thrust_profile_n=[p.thrust_n for p in points],
        # J-FAULT.CAT5.MDOT-WIRE — rocket-level mdot mirror.
        # Single-stage rockets dispatch through the ``else`` branch
        # of ``_build_propulsion`` which reads ``preset.mdot_
        # profile_kg_s``, so we MUST populate it here from the
        # rocket-level thrust curve (booster_thrust_points) to
        # avoid silently dropping the real fuel-burn profile.
        # Multi-stage rockets use this same array as their
        # rocket-level summary; the per-stage carving above already
        # populated each stage's individual ``mdot_profile_kg_s``,
        # so the runtime sees both views.
        mdot_profile_kg_s=[p.mdot_kg_s for p in points],
        S_ref=s_ref,
        L_ref=props.ref_length_m,
        D_body=reference_diameter,
        inertia_dry=props.inertia_dry,
        inertia_full=props.inertia_full,
        xcg_dry=xcg_dry,
        xcg_full=xcg_full,
        # J-MASS-REACH (2026-06-22) — snapshot the catalog design CG
        # at registry-build time so the aero builder can anchor
        # ``moment_reference_point`` to it. ``_apply_stage_overrides``
        # may rebuild ``xcg_full`` (mass_override.cg_x_m) but it must
        # not touch this field, so the live moment-arm transfer
        # correctly sees ``delta_x = cg_position_live − ref`` ≠ 0 only
        # when the operator authored an override (Rule #20 bit-exact
        # on nominal).
        xcg_full_nominal_catalog=float(xcg_full),
        moment_reference_point_m=props.moment_reference_point_m,
        moment_reference_semantics=props.moment_reference_semantics,
        damping_units=props.damping_units,
        damping_rate_reference=props.damping_rate_reference,
        low_mach_policy=props.low_mach_policy,
        static_alpha_policy=props.static_alpha_policy,
        sideslip_angle_policy=props.sideslip_angle_policy,
        force_application_policy=props.force_application_policy,
        ca_angle_policy=props.ca_angle_policy,
        ca_reynolds_coordinate=props.ca_reynolds_coordinate,
        inertia_interpolation=props.inertia_interpolation,
        use_inertia_derivative=props.use_inertia_derivative,
        # J-R7.7.5.24 — propagate optional wall thickness (Rule #16 wire).
        wall_thickness_m=float(getattr(props, "wall_thickness_m", 0.0) or 0.0),
        body_diameter_m=geometry_diameter,
        stages=stages_list,
        stage_mass_semantics=stage_mass_semantics,
        is_unpowered_glide=is_unpowered,
        catalog_propulsion_override=_read_catalog_propulsion_override(
            vehicle_yaml_path,
            propellant_mass_kg=rocket_mass_prop,
        ),
        # WING_LIFTING_SURFACE_MODELING_PLAN.md — optional lifting surface from
        # the catalog geometry. None for the wingless fleet (bit-exact).
        wing_set=_read_wing_set(vehicle_yaml_path),
    )


@lru_cache(maxsize=1)
def _registry() -> Dict[str, RocketPreset]:
    """Build the full preset registry on demand and cache it.

    Layout: ``{rocket_id: preset, alias_name: aliased_preset, ...}`` where
    aliased presets carry the alias name (so ``preset.name`` matches what
    legacy callers expect) but the physics comes from the alias target.
    """
    catalog = _rockets_mod._catalog()
    registry: Dict[str, RocketPreset] = {}

    # Canonical entries — one per fleet rocket.
    for rocket_id, entry in catalog.items():
        try:
            registry[rocket_id] = _build_preset_from_entry(rocket_id, entry)
        except (OSError, ValueError, KeyError) as exc:
            # Rule #13/#84 — the catalog API and simulator registry are one
            # fleet identity. Silently omitting a bad entry makes the UI offer
            # a rocket that the acceptance engine cannot execute. Reject the
            # whole registry build and name the exact catalog identity.
            raise RuntimeError(
                f"catalog preset {rocket_id!r} failed to load: {exc}"
            ) from exc

    # Backwards-compat aliases: the alias name takes precedence in
    # ``preset.name`` so legacy assertions (``vehicle.name == ‘single_stage_tactical’``)
    # keep passing. Missing targets are silently dropped — the alias is a
    # convenience, not a contract.
    for alias, target in _PRESET_ALIASES.items():
        if target in catalog and target in registry:
            base = registry[target]
            # J-R7.7.5.15 — preserve the per-stage breakout when the alias
            # points at a multi-stage rocket. ``stages`` is copied by
            # reference because ``StagePreset`` is a value-only dataclass
            # (no internal mutation surface) and the registry is treated
            # as read-only after construction.
            registry[alias] = RocketPreset(
                name=alias,
                description=base.description + f" (alias of {target})",
                mass_dry=base.mass_dry,
                mass_propellant=base.mass_propellant,
                burn_time_s=base.burn_time_s,
                thrust_profile_n=list(base.thrust_profile_n),
                thrust_times_s=list(base.thrust_times_s),
                S_ref=base.S_ref,
                L_ref=base.L_ref,
                D_body=base.D_body,
                inertia_dry=base.inertia_dry,
                inertia_full=base.inertia_full,
                xcg_dry=base.xcg_dry,
                xcg_full=base.xcg_full,
                # J-MASS-REACH (2026-06-22) — propagate the nominal
                # catalog CG snapshot so aliases share the same
                # moment_reference_point anchor as their canonical
                # fleet rocket.
                xcg_full_nominal_catalog=base.xcg_full_nominal_catalog,
                moment_reference_point_m=base.moment_reference_point_m,
                moment_reference_semantics=base.moment_reference_semantics,
                damping_units=base.damping_units,
                damping_rate_reference=base.damping_rate_reference,
                low_mach_policy=base.low_mach_policy,
                static_alpha_policy=base.static_alpha_policy,
                sideslip_angle_policy=base.sideslip_angle_policy,
                force_application_policy=base.force_application_policy,
                ca_angle_policy=base.ca_angle_policy,
                ca_reynolds_coordinate=base.ca_reynolds_coordinate,
                inertia_interpolation=base.inertia_interpolation,
                use_inertia_derivative=base.use_inertia_derivative,
                stages=list(base.stages),
                stage_mass_semantics=base.stage_mass_semantics,
                catalog_propulsion_override=base.catalog_propulsion_override,
            )

    return registry


def _invalidate_cache() -> None:
    """Drop the registry cache. Used by tests that swap the rocket tree."""
    _registry.cache_clear()
    _preset_for_name.cache_clear()
    _preset_names.cache_clear()
    _rockets_mod._invalidate_cache()


def list_presets() -> List[Dict]:
    """Public catalog — every fleet rocket plus the documented aliases."""
    return [p.to_dict() for p in _registry().values()]


@lru_cache(maxsize=1)
def _preset_names() -> Tuple[str, ...]:
    catalog = _rockets_mod._catalog()
    aliases = [
        alias for alias, target in _PRESET_ALIASES.items() if target in catalog
    ]
    return (*catalog.keys(), *aliases)


def list_preset_names() -> List[str]:
    """Return run identities without parsing every vehicle's physics files."""
    return list(_preset_names())


@lru_cache(maxsize=64)
def _preset_for_name(name: str) -> RocketPreset:
    """Build one requested preset without materialising the whole fleet.

    A run needs one vehicle, while ``_registry()`` eagerly parses every
    catalog entry. Keeping the full registry for the catalog-list endpoint
    but using this per-identity cache on the run hot path removes that
    unrelated first-run disk/CSV/YAML cost.
    """
    catalog = _rockets_mod._catalog()
    canonical_name = _PRESET_ALIASES.get(name, name)
    entry = catalog.get(canonical_name)
    if entry is None:
        available = sorted(set(catalog) | set(_PRESET_ALIASES))
        raise KeyError(
            f"unknown preset '{name}' (have: {available[:6]}…, {len(available)} total)"
        )

    base = _build_preset_from_entry(canonical_name, entry)
    if canonical_name == name:
        return base
    return dataclasses.replace(
        base,
        name=name,
        description=base.description + f" (alias of {canonical_name})",
    )


def get_preset(name: str) -> RocketPreset:
    return _preset_for_name(name)


def catalog_propulsion_kind(name: str) -> str:
    """Return the propulsion kind that an unmodified catalog run executes."""
    override = get_preset(name).catalog_propulsion_override
    return str(override.kind) if override is not None else "solid"


# ---------------------------------------------------------------------------
# Standard atmosphere altitude grid — kept as a module constant so the
# wind-profile builder can re-use the exact same nodes when interpolating
# the user-supplied profile (the AtmosphereTable wind columns must be
# aligned 1:1 with ``altitude_m`` for the C++ interpolator to work).
#
# F8 / Rule #64: these values MUST stay bit-identical to the C++ SSOT header
# core_cpp/include/jihad/dynamics/us_std_1976_table.hpp (consumed by both
# simulator factories). Cross-language drift is pinned by
# py_glue/tests/test_us_std_table_parity.py — edit the C++ header first,
# then this copy, then the parity test will confirm agreement.
_STD_ALTITUDE_M: List[float] = [
    0.0,
    1000.0,
    5000.0,
    10000.0,
    20000.0,
    50000.0,
    100000.0,
]
_STD_PRESSURE_PA: List[float] = [
    101325.0,
    89876.0,
    54048.0,
    26500.0,
    5529.3,
    79.78,
    0.032,
]
_STD_TEMPERATURE_K: List[float] = [
    288.15,
    281.65,
    255.65,
    223.15,
    216.65,
    270.65,
    195.08,
]
_STD_DENSITY_KG_M3: List[float] = [
    1.225,
    1.1117,
    0.7364,
    0.4135,
    0.0889,
    0.001027,
    5.6e-7,
]
_STD_SPEED_OF_SOUND_M_S: List[float] = [
    340.29,
    336.43,
    320.55,
    299.53,
    295.07,
    329.80,
    280.0,
]

# R7.PAGE27 — ISA sea-level references for the Stage 2.6 surface-condition
# deviation knobs. These mirror api/mission.ts ISA_SURFACE_TEMP_C /
# ISA_SURFACE_PRESSURE_HPA and the wizard MISSION_ENVIRONMENT_DEFAULTS
# (15 °C, 1013.25 hPa) so the Page 2.9 solve preview and the Stage-4 6-DOF run
# subtract/normalise against the SAME baseline (Rule #14 / Rule #23 — one
# conceptual source, no drift). Authoring exactly these values ⇒ ΔT=0, k_P=1
# ⇒ the atmosphere table is untouched (bit-exact legacy, Rule #20).
_ISA_SEA_LEVEL_TEMP_C: float = 15.0
_ISA_SEA_LEVEL_PRESSURE_HPA: float = 1013.25
# Lowest absolute temperature the offset profile is allowed to reach (K). The
# Pydantic Field bounds on surface_temperature_c already keep ΔT well above the
# point where any table row would hit this floor; this is the native-caller
# defense (Rule #32) for direct presets.py callers (harnesses, tests) that
# bypass the wire validation — a sub-floor T' would poison ρ (÷T) and a (√T).
_MIN_PROFILE_TEMP_K: float = 1.0


def _humidity_density_factor(
    humidity_pct: float | None,
    surface_temperature_c: float | None,
    surface_pressure_hpa: float | None,
) -> float:
    """R7.PAGE27 — Density multiplier for the surface relative humidity (RH).

    Humid air is LIGHTER than dry air at the same (T, P) because the water
    molecule (M_v ≈ 18.015 g/mol) is lighter than dry air (M_d ≈ 28.964 g/mol).
    The fractional density reduction is

        f_h = ρ_humid/ρ_dry = 1 − (e/P)·(1 − M_v/M_d) = 1 − 0.378·(e/P)

    where e = (RH/100)·e_s is the actual water-vapour partial pressure and e_s
    is the saturation vapour pressure at the surface temperature via the Magnus
    /Tetens formula (T in °C, e_s in hPa):

        e_s = 6.1078 · 10^(7.5·T / (T + 237.3))

    The US-Standard-1976 baseline is DRY air, so RH = 0 (or ``None``) ⇒
    f_h = 1.0 (identity, bit-exact). The effect is small — at 30 °C, 100 % RH
    it is ≈ 1.6 % — and is applied as a single surface-derived factor to the
    whole density column (consistent with the surface-pressure-ratio model;
    humidity falls off with altitude in reality, so this is a slight over-
    estimate aloft, but the drag-dominant region is the humid low atmosphere).
    The speed-of-sound humidity effect (~0.3 %, partly self-cancelling between
    the lighter gas and the lower γ) is intentionally omitted (Rule #34 —
    documented simplification).
    """
    if humidity_pct is None or humidity_pct <= 0.0:
        return 1.0
    t_surf_c = (
        _ISA_SEA_LEVEL_TEMP_C if surface_temperature_c is None else float(surface_temperature_c)
    )
    p_surf_hpa = (
        _ISA_SEA_LEVEL_PRESSURE_HPA if surface_pressure_hpa is None else float(surface_pressure_hpa)
    )
    # Magnus denominator (t + 237.3) is strictly positive over the wire-bounded
    # surface-temperature window [-80, 60] °C (→ [157.3, 297.3]); guard anyway
    # for direct callers (Rule #32 native-caller defense).
    if not (t_surf_c + 237.3 > 0.0) or not (p_surf_hpa > 0.0):
        raise ValueError(
            f"humidity factor inputs out of range (T={t_surf_c} C, P={p_surf_hpa} hPa)"
        )
    e_s_hpa = 6.1078 * (10.0 ** (7.5 * t_surf_c / (t_surf_c + 237.3)))
    e_hpa = (float(humidity_pct) / 100.0) * e_s_hpa
    factor = 1.0 - 0.378 * (e_hpa / p_surf_hpa)
    # Physical inputs keep f_h ≳ 0.95; a non-positive factor means corrupt
    # input — fail loud rather than invert the density (Rule #13).
    if not (factor > 0.0):
        raise ValueError(
            f"humidity density factor non-positive ({factor:.6g}) — "
            f"check RH={humidity_pct}% / T={t_surf_c} C / P={p_surf_hpa} hPa"
        )
    return factor


def _apply_surface_conditions(
    pressure_Pa: List[float],
    temperature_K: List[float],
    density_kg_m3: List[float],
    speed_of_sound_m_s: List[float],
    surface_temperature_c: float | None,
    surface_pressure_hpa: float | None,
    humidity_pct: float | None = None,
) -> tuple[List[float], List[float], List[float], List[float]]:
    """R7.PAGE27 — Apply the Stage 2.6 Environment surface conditions to the
    standard-atmosphere columns so they reach the 6-DOF run (Rule #16 / #31 /
    #36 — closing the F12 partial-runtime-reach gap where surface_temp_c /
    surface_pressure_hpa / humidityPct only fed the Page 2.9 solver hash (temp/
    pressure) or nothing at all (humidity), never any flight physics).

    A constant temperature offset (the standard hot-day / cold-day atmosphere
    of MIL-STD-210), a surface-pressure ratio, and a relative-humidity density
    factor scale the whole column. The gas constant cancels in the ratios, so
    the recompute is exact w.r.t. the table's own R (no assumed R_specific):

        ΔT  = surface_temperature_c − 15 °C          (ISA sea-level ref)
        k_P = surface_pressure_hpa / 1013.25 hPa     (ISA sea-level ref)
        f_h = 1 − 0.378·e/P                           (see _humidity_density_factor)
        T'(h) = T(h) + ΔT
        P'(h) = P(h) · k_P
        ρ'(h) = ρ(h) · k_P · T(h)/(T(h)+ΔT) · f_h    (ρ ∝ P/T, humid air lighter)
        a'(h) = a(h) · sqrt((T(h)+ΔT)/T(h))          (a ∝ √T; humidity effect omitted)

    A hot day (surface_temperature_c > 15) thins the air everywhere → higher
    apogee + lower dynamic pressure at a given altitude; a high-pressure day
    (surface_pressure_hpa > 1013.25) thickens it; higher humidity thins it
    slightly. ``None`` for any knob ⇒ that factor is identity (ISA dry air), so
    an unauthored / ISA-default page is bit-exact (Rule #20). NOTE: the Page 2.6
    atmosphere isa/custom toggle gates whether ANY of these reach the run — the
    caller (useSimStore / app.py) forwards ``None`` in ISA mode (the values are
    the reference display), so this function only ever sees authored deviations.

    The surface (h=0) density ratio ρ'(0)/ρ(0) = k_P · T₀/(T₀+ΔT) · f_h equals
    the mission-solve ``density_factor`` (api/mission.ts isaDensityRatio ×
    humidityDensityFactor) exactly, so the run and the Page 2.9 preview agree
    on the same air.

    Returns COPIES — the shared ``_STD_*`` module constants are never mutated.
    """
    delta_t_k = (
        0.0
        if surface_temperature_c is None
        else float(surface_temperature_c) - _ISA_SEA_LEVEL_TEMP_C
    )
    pressure_ratio = (
        1.0
        if surface_pressure_hpa is None
        else float(surface_pressure_hpa) / _ISA_SEA_LEVEL_PRESSURE_HPA
    )
    humidity_factor = _humidity_density_factor(
        humidity_pct, surface_temperature_c, surface_pressure_hpa
    )
    # Bit-exact no-op for the ISA / unauthored path (Rule #20): return the
    # columns unchanged (caller passes the shared constants straight through).
    if delta_t_k == 0.0 and pressure_ratio == 1.0 and humidity_factor == 1.0:
        return pressure_Pa, temperature_K, density_kg_m3, speed_of_sound_m_s
    # Rule #13 fail-loud (native-caller defense, Rule #32): a sub-floor surface
    # pressure would zero/negate the column. The wire bound (Field gt=0) guards
    # the operator path; raise for direct callers so the run dies loudly rather
    # than producing a vacuum atmosphere silently.
    if not (pressure_ratio > 0.0):
        raise ValueError(
            "surface_pressure_hpa must be positive "
            f"(got ratio {pressure_ratio:.6g} vs ISA 1013.25 hPa)"
        )
    out_p: List[float] = []
    out_t: List[float] = []
    out_rho: List[float] = []
    out_a: List[float] = []
    for p_pa, t_k, rho, a_ms in zip(pressure_Pa, temperature_K, density_kg_m3, speed_of_sound_m_s):
        t_new = t_k + delta_t_k
        # Rule #12 / #32 — an out-of-envelope ΔT could drive a high-altitude row
        # non-positive; reject loudly before it poisons ρ (÷T) and a (√T).
        if not (t_new >= _MIN_PROFILE_TEMP_K):
            raise ValueError(
                "surface temperature offset drives the atmosphere below "
                f"{_MIN_PROFILE_TEMP_K} K at a table row "
                f"(T={t_k:.3f} K + ΔT={delta_t_k:.3f} K = {t_new:.3f} K)"
            )
        out_p.append(p_pa * pressure_ratio)
        out_t.append(t_new)
        out_rho.append(rho * pressure_ratio * (t_k / t_new) * humidity_factor)
        out_a.append(a_ms * math.sqrt(t_new / t_k))
    return out_p, out_t, out_rho, out_a


def _interpolate_wind_profile(
    profile: List[Dict[str, float]],
) -> tuple[List[float], List[float], List[float]]:
    """R3.x — Sample a user-supplied wind profile onto the standard
    atmosphere altitude grid.

    The Vue wizard authors wind nodes at arbitrary altitudes (e.g.
    0 m → 5 m/s, 500 m → 12 m/s, 5000 m → 30 m/s). The C++
    ``AtmosphereModel`` requires its wind columns to be the same
    length as ``altitude_m``, so we resample via numpy linear
    interpolation here. Out-of-range altitudes clamp to the nearest
    profile node (numpy default), matching the C++ ``linear_interp``
    bounds policy.

    Returns (north, east, down) lists, each ``len(_STD_ALTITUDE_M)``
    long.

    @req SR-AER-WIND-001
    """
    if not profile:
        zero = [0.0] * len(_STD_ALTITUDE_M)
        return zero, list(zero), list(zero)

    # Sort by altitude — the wizard cannot guarantee order and numpy
    # requires monotonic xp.
    sorted_nodes = sorted(profile, key=lambda n: float(n["altitude_m"]))
    xp = [float(n["altitude_m"]) for n in sorted_nodes]
    fp_n = [float(n.get("north_m_s", 0.0)) for n in sorted_nodes]
    fp_e = [float(n.get("east_m_s", 0.0)) for n in sorted_nodes]
    fp_d = [float(n.get("down_m_s", 0.0)) for n in sorted_nodes]

    grid = np.asarray(_STD_ALTITUDE_M)
    return (
        np.interp(grid, xp, fp_n).tolist(),
        np.interp(grid, xp, fp_e).tolist(),
        np.interp(grid, xp, fp_d).tolist(),
    )


# J-R7.59.6 — legacy default atmosphere latitude (Page 2.2 deep-inspection
# latitude physics-reach finding). The standard atmosphere indexes a latitude-dependent surface
# gravity (g0_lat_, AtmosphereModel::compute_gravity_params) into the ISA
# geopotential→density profile. Before the launch-site latitude was wired
# through (below), EVERY run used this fixed value regardless of where the
# operator placed the pad. Kept as the default so a caller that does NOT
# author a launch latitude (raw-preset runs, the verify/gcs harnesses, every
# pre-J-R7.59.6 baseline) stays bit-exact (Rule #20). 24.5° is the historical
# JIHAD reference latitude.
_DEFAULT_ATMOSPHERE_LATITUDE_RAD = 24.5 * D2R


def _standard_atmosphere(
    wind_profile: List[Dict[str, float]] | None = None,
    latitude_rad: float = _DEFAULT_ATMOSPHERE_LATITUDE_RAD,
    surface_temperature_c: float | None = None,
    surface_pressure_hpa: float | None = None,
    humidity_pct: float | None = None,
    density_offset_frac: float = 0.0,
) -> "m13_py.atmosphere.AtmosphereModel":
    """Build the standard atmosphere, optionally with a user wind profile.

    When ``wind_profile`` is non-empty the wind columns are filled and
    ``wind_table_enabled`` is set, so ``get_properties(altitude)``
    returns altitude-interpolated wind. When None or empty the model
    is bit-exact to the legacy ``_standard_atmosphere()``.

    ``latitude_rad`` (J-R7.59.6) selects the geodetic latitude used for the
    atmosphere's latitude-dependent ISA surface-gravity reference. Defaults
    to the legacy 24.5° so omitting it is bit-exact. NOTE: this field feeds
    only ``AtmosphereProperties.g`` / ``h_geopotential`` (NOT the table-
    interpolated density), and the 6-DOF EOM does not read it — so it is a
    consistency knob, not the trajectory effect. The launch latitude bends
    the FLIGHT through the EOM gravity model (WGS84 Somigliana), wired in
    ``build_simulator_with_aero_report`` (Page 2.2 latitude physics-reach finding, Rule #16/#31).

    ``surface_temperature_c`` / ``surface_pressure_hpa`` (R7.PAGE27) are the
    Stage 2.6 Environment surface conditions. They scale the table columns via
    :func:`_apply_surface_conditions` (constant ΔT hot/cold day + pressure
    ratio) so the operator's authored surface air finally reaches the 6-DOF
    density / speed-of-sound the EOM integrates (Rule #16/#31/#36 — closes the
    F12 gap where they only fed the Page 2.9 solver hash). ``None`` for either
    ⇒ that factor is ISA identity, so an unauthored / ISA-default page is
    bit-exact (Rule #20).
    """
    has_wind = bool(wind_profile)
    if has_wind:
        wn, we, wd = _interpolate_wind_profile(wind_profile or [])
    else:
        wn, we, wd = None, None, None
    pressure_Pa, temperature_K, density_kg_m3, speed_of_sound_m_s = _apply_surface_conditions(
        _STD_PRESSURE_PA,
        _STD_TEMPERATURE_K,
        _STD_DENSITY_KG_M3,
        _STD_SPEED_OF_SOUND_M_S,
        surface_temperature_c,
        surface_pressure_hpa,
        humidity_pct,
    )
    return m13_py.atmosphere.AtmosphereModel(
        altitude_m=_STD_ALTITUDE_M,
        pressure_Pa=pressure_Pa,
        temperature_K=temperature_K,
        density_kg_m3=density_kg_m3,
        speed_of_sound_m_s=speed_of_sound_m_s,
        wind_north_m_s=wn,
        wind_east_m_s=we,
        wind_down_m_s=wd,
        latitude_rad=latitude_rad,
        wind_table_enabled=has_wind,
        # J-ENV-MSIS (Tier-2 MC) — 0.0 default keeps every existing caller
        # bit-exact (Rule #20).
        density_offset_frac=density_offset_frac,
    )


# ===========================================================================
# J-ENV-MSIS — Empirical-atmosphere profile loader (frozen CSV SSOT).
# ===========================================================================
# The frozen MSIS/ISA CSV library lives under the same web/public SSOT tree as
# the rocket models (§6.2 discipline applied to a NEW resource). The loader
# reads a committed, SHA-256-sealed table and hands the SAME columns to the
# SAME AtmosphereModel the ISA path uses (D3 — no analytic MSIS port; the CSV
# is the only produced artefact, consumed bit-identically across C++/Py/WASM).
_ATMOSPHERE_PROFILES_DIR: Path = (
    _rockets_mod._REPO_ROOT / "web" / "public" / "data" / "atmosphere_profiles"
)

# Wire default: profile_id == None ⇒ the legacy 7-point ISA table via
# _standard_atmosphere (bit-exact, Rule #20). Selecting "isa_standard" instead
# reads the committed 12-row US-Std-1976 CSV (extended to 86 km) — a superset,
# NOT bit-identical to the legacy 7-point grid, so the default stays None.
_ATMOSPHERE_CSV_COLUMNS: Tuple[str, ...] = (
    "altitude_m",
    "pressure_Pa",
    "temperature_K",
    "density_kg_m3",
    "speed_of_sound_m_s",
    "wind_north_m_s",
    "wind_east_m_s",
    "wind_down_m_s",
)
_LEGACY_ATMOSPHERE_LAYER_COLUMNS: Tuple[str, ...] = (
    "geopotential_base_altitude_m",
    "base_temperature_K",
    "base_pressure_Pa",
)
_RAJ_V4_LAYERED_EVALUATOR = "legacy_layered_raj_v4"


class AtmosphereProfileError(RuntimeError):
    """A named atmosphere profile is missing, malformed, or fails its seal.

    Rule #13 fail-loud: the run must die with a clear cause rather than
    silently substituting ISA when the operator asked for a climatology
    profile (Rule #36 — no phantom provenance).
    """


def _sha256_file(path: Path) -> str:
    """SHA-256 of a file's raw bytes (Rule #67/#68 seal recomputation)."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _atmosphere_bundle_sha256(component_seals: Mapping[str, str]) -> str:
    """Canonical bundle seal over every runtime-consumed profile file."""
    payload = json.dumps(
        dict(sorted(component_seals.items())),
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


@lru_cache(maxsize=8)
def _load_legacy_atmosphere_payload(
    profile_id: str,
    main_csv_sha256: str,
    legacy_layers_sha256: str,
    legacy_config_sha256: str,
    bundle_sha256: str,
) -> Tuple[Tuple[Tuple[float, ...], ...], Dict[str, Any]]:
    """Load and seal-verify the Raj-v4 layer anchors + evaluator config."""
    prof_dir = (_ATMOSPHERE_PROFILES_DIR / profile_id).resolve()
    layers_path = prof_dir / "legacy_layers.csv"
    config_path = prof_dir / "legacy_config.json"
    if not layers_path.is_file() or not config_path.is_file():
        raise AtmosphereProfileError(
            f"legacy atmosphere profile {profile_id!r} requires "
            "legacy_layers.csv + legacy_config.json"
        )

    actual_layers_sha = _sha256_file(layers_path).lower()
    actual_config_sha = _sha256_file(config_path).lower()
    if actual_layers_sha != legacy_layers_sha256:
        raise AtmosphereProfileError(
            f"legacy atmosphere profile {profile_id!r} layer SHA-256 "
            "mismatch — sidecar tampered or provenance stale (Rule #68)"
        )
    if actual_config_sha != legacy_config_sha256:
        raise AtmosphereProfileError(
            f"legacy atmosphere profile {profile_id!r} config SHA-256 "
            "mismatch — sidecar tampered or provenance stale (Rule #68)"
        )
    actual_bundle_sha = _atmosphere_bundle_sha256(
        {
            "atmosphere_table.csv": main_csv_sha256,
            "legacy_config.json": actual_config_sha,
            "legacy_layers.csv": actual_layers_sha,
        }
    )
    if actual_bundle_sha != bundle_sha256:
        raise AtmosphereProfileError(
            f"legacy atmosphere profile {profile_id!r} bundle SHA-256 "
            "mismatch — not every runtime input is covered (Rule #67)"
        )

    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise AtmosphereProfileError(
            f"legacy atmosphere profile {profile_id!r} config is invalid JSON"
        ) from exc
    if not isinstance(config, dict):
        raise AtmosphereProfileError(
            f"legacy atmosphere profile {profile_id!r} config is not an object"
        )
    if config.get("evaluator") != _RAJ_V4_LAYERED_EVALUATOR:
        raise AtmosphereProfileError(
            f"legacy atmosphere profile {profile_id!r} has unsupported "
            f"evaluator {config.get('evaluator')!r}"
        )

    lines = _read_system_csv_lines(layers_path)
    header = tuple(cell.strip() for cell in lines[0].split(","))
    if header != _LEGACY_ATMOSPHERE_LAYER_COLUMNS:
        raise AtmosphereProfileError(
            f"legacy atmosphere profile {profile_id!r} layer header mismatch"
        )
    columns: List[List[float]] = [[], [], []]
    for lineno, row in enumerate(lines[1:], start=2):
        if not row.strip():
            continue
        cells = row.split(",")
        if len(cells) != 3:
            raise AtmosphereProfileError(
                f"legacy atmosphere profile {profile_id!r} layer row "
                f"{lineno}: expected 3 cells, got {len(cells)}"
            )
        for index, cell in enumerate(cells):
            try:
                value = float(cell)
            except ValueError as exc:
                raise AtmosphereProfileError(
                    f"legacy atmosphere profile {profile_id!r} layer row "
                    f"{lineno}: non-numeric {cell!r}"
                ) from exc
            if not math.isfinite(value):
                raise AtmosphereProfileError(
                    f"legacy atmosphere profile {profile_id!r} layer row {lineno}: non-finite value"
                )
            columns[index].append(value)
    if len(columns[0]) != 158:
        raise AtmosphereProfileError(
            f"legacy atmosphere profile {profile_id!r} must contain exactly "
            f"158 layer rows, got {len(columns[0])}"
        )
    return tuple(tuple(column) for column in columns), config


@lru_cache(maxsize=32)
def _load_atmosphere_profile_raw(
    profile_id: str,
) -> Tuple[Tuple[Tuple[float, ...], ...], Dict[str, Any]]:
    """Read + seal-verify a frozen atmosphere profile CSV.

    Returns ``(columns, provenance)`` where ``columns`` is an 8-tuple of
    equal-length float tuples in ``_ATMOSPHERE_CSV_COLUMNS`` order and
    ``provenance`` is the parsed ``provenance.yaml`` dict.

    Fail-loud (Rule #13) on: unknown id, path traversal, missing files, bad
    header, ragged rows, non-monotone altitude, or a SHA-256 mismatch against
    the committed seal (Rule #67/#68 — a tampered climatology table is a
    provenance breach, not a silent fallback).

    Cached (deterministic, Rule #20): the frozen bytes never change at
    runtime, so the parse + seal check runs once per profile id.
    """
    # Rule #12/#32 — reject anything that is not a bare directory name so a
    # crafted id ("../../etc") cannot escape the profile tree. Also reject
    # any id starting with '_' because the profile tree reserves that prefix
    # for non-profile siblings (e.g. ``_schema/`` schema definitions,
    # historical ``_tmp_*`` scratch profiles). ``regenerate_atmosphere_index``
    # already excludes ``_``-prefixed directories from the index (Rule #67
    # — the seal only covers what the index lists); this loader mirrors that
    # exclusion at read time so a caller cannot bypass the index by naming
    # the folder directly and quietly pull in unsealed / non-profile bytes
    # (J-ATM-UNIFY.0b hardening, 2026-07-14 — closes A5).
    if (
        not profile_id
        or "/" in profile_id
        or "\\" in profile_id
        or profile_id in (".", "..")
        or profile_id.startswith("_")
    ):
        raise AtmosphereProfileError(f"invalid atmosphere_profile_id {profile_id!r}")
    prof_dir = (_ATMOSPHERE_PROFILES_DIR / profile_id).resolve()
    try:
        prof_dir.relative_to(_ATMOSPHERE_PROFILES_DIR.resolve())
    except ValueError as exc:  # pragma: no cover - defensive
        raise AtmosphereProfileError(
            f"atmosphere_profile_id {profile_id!r} escapes the profile tree"
        ) from exc
    csv_path = prof_dir / "atmosphere_table.csv"
    prov_path = prof_dir / "provenance.yaml"
    if not csv_path.is_file() or not prov_path.is_file():
        raise AtmosphereProfileError(
            f"atmosphere profile {profile_id!r} not found under "
            f"{_ATMOSPHERE_PROFILES_DIR} (expected atmosphere_table.csv + "
            f"provenance.yaml)"
        )
    prov = yaml.safe_load(prov_path.read_text(encoding="utf-8")) or {}
    if not isinstance(prov, dict):
        raise AtmosphereProfileError(f"provenance.yaml for {profile_id!r} is not a mapping")
    # Rule #67/#68 — recompute the seal and reject a tampered table BEFORE it
    # reaches the run atmosphere. The committed sha256 covers the CSV bytes.
    sealed = str(prov.get("sha256", "")).strip().lower()
    actual = _sha256_file(csv_path).lower()
    if not sealed:
        raise AtmosphereProfileError(
            f"atmosphere profile {profile_id!r} has no sha256 seal in provenance.yaml (Rule #67)"
        )
    if actual != sealed:
        raise AtmosphereProfileError(
            f"atmosphere profile {profile_id!r} SHA-256 mismatch — table "
            f"tampered or provenance stale (sealed {sealed[:12]}…, "
            f"actual {actual[:12]}…). Regenerate via the MSIS generator "
            f"(Rule #68)."
        )
    lines = _read_system_csv_lines(csv_path)
    header = [c.strip() for c in lines[0].split(",")]
    if tuple(header) != _ATMOSPHERE_CSV_COLUMNS:
        raise AtmosphereProfileError(
            f"atmosphere profile {profile_id!r} header mismatch: "
            f"expected {list(_ATMOSPHERE_CSV_COLUMNS)}, got {header}"
        )
    cols: List[List[float]] = [[] for _ in _ATMOSPHERE_CSV_COLUMNS]
    for lineno, row in enumerate(lines[1:], start=2):
        if not row.strip():
            continue
        cells = row.split(",")
        if len(cells) != len(_ATMOSPHERE_CSV_COLUMNS):
            raise AtmosphereProfileError(
                f"atmosphere profile {profile_id!r} row {lineno}: expected "
                f"{len(_ATMOSPHERE_CSV_COLUMNS)} columns, got {len(cells)}"
            )
        for i, cell in enumerate(cells):
            try:
                cols[i].append(float(cell))
            except ValueError as exc:
                raise AtmosphereProfileError(
                    f"atmosphere profile {profile_id!r} row {lineno} "
                    f"column {_ATMOSPHERE_CSV_COLUMNS[i]}: non-numeric "
                    f"{cell!r}"
                ) from exc
    if len(cols[0]) < 2:
        raise AtmosphereProfileError(f"atmosphere profile {profile_id!r} needs >= 2 rows")
    # Rule #32 — the C++ interpolator requires strictly increasing altitude.
    alt = cols[0]
    for k in range(1, len(alt)):
        if not (alt[k] > alt[k - 1]):
            raise AtmosphereProfileError(
                f"atmosphere profile {profile_id!r} altitude not strictly "
                f"increasing at row {k + 2} ({alt[k - 1]} → {alt[k]})"
            )
    evaluator = str(prov.get("evaluator", "tabulated_linear"))
    if evaluator == _RAJ_V4_LAYERED_EVALUATOR:
        required_seals = (
            "legacy_layers_sha256",
            "legacy_config_sha256",
            "bundle_sha256",
        )
        missing = [key for key in required_seals if not prov.get(key)]
        if missing:
            raise AtmosphereProfileError(
                f"legacy atmosphere profile {profile_id!r} provenance missing {missing}"
            )
        _load_legacy_atmosphere_payload(
            profile_id,
            actual,
            str(prov["legacy_layers_sha256"]).strip().lower(),
            str(prov["legacy_config_sha256"]).strip().lower(),
            str(prov["bundle_sha256"]).strip().lower(),
        )
    elif evaluator != "tabulated_linear":
        raise AtmosphereProfileError(
            f"atmosphere profile {profile_id!r} has unsupported evaluator {evaluator!r}"
        )
    return tuple(tuple(c) for c in cols), prov


# The provenance keys echoed back to the operator (Rule #36/#88 disclosure).
# Kept explicit so a future provenance-schema field does not silently leak.
_ATMOSPHERE_PROVENANCE_ECHO_KEYS: Tuple[str, ...] = (
    "profile_id",
    "model",
    "msis_version",
    "wind_model",
    "wind_is_estimate",
    "date_utc",
    "lat_deg",
    "lon_deg",
    "ground_altitude_m",
    "f107",
    "f107a",
    "ap",
    "alt_min_m",
    "alt_max_m",
    "row_count",
    "physical_validation_level",
    "evaluator",
    "bundle_sha256",
    "sha256",
)


def atmosphere_profile_provenance(
    profile_id: str,
    *,
    launch_altitude_m: float | None = None,
) -> Dict[str, Any]:
    """Public: the sealed provenance subset for a profile (RunResponse echo).

    Rule #36/#88 — the run response names WHICH climatology table produced the
    numbers (model, F10.7, Ap, seal, validation level) so the operator never
    mistakes MSIS output for ISA. Raises :class:`AtmosphereProfileError` on a
    missing / broken profile (the loader verifies the seal).
    """
    _cols, prov = _load_atmosphere_profile_raw(profile_id)
    echo: Dict[str, Any] = {"profile_id": profile_id}
    for key in _ATMOSPHERE_PROVENANCE_ECHO_KEYS:
        if key in prov:
            echo[key] = prov[key]
    if str(prov.get("evaluator")) == _RAJ_V4_LAYERED_EVALUATOR:
        _layers, config = _load_legacy_atmosphere_payload(
            profile_id,
            str(prov["sha256"]).strip().lower(),
            str(prov["legacy_layers_sha256"]).strip().lower(),
            str(prov["legacy_config_sha256"]).strip().lower(),
            str(prov["bundle_sha256"]).strip().lower(),
        )
        initialization = config.get("reference_initialization")
        if not isinstance(initialization, dict):
            raise AtmosphereProfileError(
                f"legacy atmosphere profile {profile_id!r} config requires "
                "reference_initialization"
            )
        resolved_anchor = (
            float(initialization["launch_altitude_m"])
            if launch_altitude_m is None
            else float(launch_altitude_m)
        )
        if not math.isfinite(resolved_anchor):
            raise AtmosphereProfileError("legacy atmosphere launch anchor must be finite")
        echo.update(
            {
                "surface_anchor_mode": "mission_launch",
                "surface_anchor_altitude_m": resolved_anchor,
                "surface_anchor_temperature_K": float(
                    initialization["surface_temperature_K"]
                ),
            }
        )
    return echo


def _reanchor_legacy_temperature_layers(
    legacy_layers: Tuple[Tuple[float, ...], ...],
    initialization: Mapping[str, Any],
    launch_altitude_m: float,
) -> Tuple[Tuple[float, ...], ...]:
    """Reproduce ``ATMOSP.CPP`` lower-layer anchoring for this mission.

    The sealed layer/config bytes remain untouched.  Only the runtime copy of
    the first 45 temperature bases is recomputed from the mission launch
    altitude and the sealed surface temperature, exactly like the old program
    after it selected the atmosphere table.
    """

    anchor = float(launch_altitude_m)
    if not math.isfinite(anchor):
        raise AtmosphereProfileError("legacy atmosphere launch anchor must be finite")
    if len(legacy_layers) != 3 or any(len(column) != 158 for column in legacy_layers):
        raise AtmosphereProfileError("legacy atmosphere layer payload must be 3 x 158")
    base_altitudes, base_temperatures, base_pressures = legacy_layers
    surface_temperature_K = float(initialization["surface_temperature_K"])
    denominator = float(base_altitudes[44]) - anchor
    if abs(denominator) <= 1.0e-9:
        raise AtmosphereProfileError(
            "legacy atmosphere launch altitude coincides with the 11 km "
            "temperature anchor"
        )
    slope = (float(base_temperatures[44]) - surface_temperature_K) / denominator
    adjusted_temperatures = list(base_temperatures)
    for index in range(45):
        adjusted_temperatures[index] = float(
            np.float32(
                surface_temperature_K
                + slope * (float(base_altitudes[index]) - anchor)
            )
        )
    return (
        tuple(base_altitudes),
        tuple(adjusted_temperatures),
        tuple(base_pressures),
    )


def _atmosphere_from_profile(
    profile_id: str,
    wind_profile: List[Dict[str, float]] | None = None,
    latitude_rad: float | None = None,
    surface_temperature_c: float | None = None,
    surface_pressure_hpa: float | None = None,
    humidity_pct: float | None = None,
    density_offset_frac: float = 0.0,
    launch_altitude_m: float | None = None,
) -> "m13_py.atmosphere.AtmosphereModel":
    """Build an :class:`AtmosphereModel` from a frozen climatology profile.

    Drop-in replacement for :func:`_standard_atmosphere` when the operator
    selects a named profile. The frozen CSV supplies the base
    ``(altitude, pressure, temperature, density, speed-of-sound [+ wind])``
    columns; the Stage 2.6 surface conditions (ΔT / pressure ratio / humidity)
    scale them exactly as on the ISA path (:func:`_apply_surface_conditions`),
    so authoring surface air stays consistent whichever profile is chosen.

    Wind precedence (D5): an operator-authored ``wind_profile`` (Stage 2.6
    wind nodes) OVERRIDES the profile's embedded climatology wind — the
    operator's explicit choice wins. When no wind_profile is given, the
    profile's own ``wind_*`` columns are used (MSIS ``simple``/``hwm14``
    winds, or zero for ISA / ``wind_model: none``).

    ``density_offset_frac`` (Tier-2 MC, default 0.0 ⇒ bit-exact) applies a
    uniform density bias in the C++ model (Rule #20).
    """
    cols, prov = _load_atmosphere_profile_raw(profile_id)
    altitude_m = list(cols[0])
    base_p = list(cols[1])
    base_t = list(cols[2])
    base_rho = list(cols[3])
    base_a = list(cols[4])
    prof_wn = list(cols[5])
    prof_we = list(cols[6])
    prof_wd = list(cols[7])

    evaluator = str(prov.get("evaluator", "tabulated_linear"))
    legacy_layers: Tuple[Tuple[float, ...], ...] | None = None
    legacy_config: Dict[str, Any] | None = None
    if evaluator == _RAJ_V4_LAYERED_EVALUATOR:
        if any(
            value is not None
            for value in (
                surface_temperature_c,
                surface_pressure_hpa,
                humidity_pct,
            )
        ):
            raise AtmosphereProfileError(
                f"atmosphere profile {profile_id!r} reproduces the sealed "
                "Raj-v4 25 C / 2200 m reference and cannot be combined with "
                "modern surface-condition offsets; choose another profile "
                "or keep the Environment surface mode on reference"
            )
        legacy_layers, legacy_config = _load_legacy_atmosphere_payload(
            profile_id,
            str(prov["sha256"]).strip().lower(),
            str(prov["legacy_layers_sha256"]).strip().lower(),
            str(prov["legacy_config_sha256"]).strip().lower(),
            str(prov["bundle_sha256"]).strip().lower(),
        )
        initialization = legacy_config.get("reference_initialization")
        if not isinstance(initialization, dict):
            raise AtmosphereProfileError(
                f"legacy atmosphere profile {profile_id!r} config requires "
                "reference_initialization"
            )
        effective_launch_altitude_m = (
            float(initialization["launch_altitude_m"])
            if launch_altitude_m is None
            else float(launch_altitude_m)
        )
        legacy_layers = _reanchor_legacy_temperature_layers(
            legacy_layers,
            initialization,
            effective_launch_altitude_m,
        )
        pressure_Pa = base_p
        temperature_K = base_t
        density_kg_m3 = base_rho
        speed_of_sound_m_s = base_a
    else:
        pressure_Pa, temperature_K, density_kg_m3, speed_of_sound_m_s = _apply_surface_conditions(
            base_p,
            base_t,
            base_rho,
            base_a,
            surface_temperature_c,
            surface_pressure_hpa,
            humidity_pct,
        )

    if wind_profile:
        # Resample the operator's wind nodes onto THIS profile's altitude grid
        # (the C++ interpolator needs wind columns aligned 1:1 with altitude).
        sorted_nodes = sorted(wind_profile, key=lambda n: float(n["altitude_m"]))
        xp = [float(n["altitude_m"]) for n in sorted_nodes]
        fp_n = [float(n.get("north_m_s", 0.0)) for n in sorted_nodes]
        fp_e = [float(n.get("east_m_s", 0.0)) for n in sorted_nodes]
        fp_d = [float(n.get("down_m_s", 0.0)) for n in sorted_nodes]
        grid = np.asarray(altitude_m)
        wn = np.interp(grid, xp, fp_n).tolist()
        we = np.interp(grid, xp, fp_e).tolist()
        wd = np.interp(grid, xp, fp_d).tolist()
        has_wind = True
    else:
        # Use the profile's embedded climatology wind. A profile with all-zero
        # wind columns (ISA / wind_model:none) is functionally wind-free, but
        # enabling the table is harmless (zeros interpolate to zero) and keeps
        # the has_wind flag honest to the CSV contents.
        wn, we, wd = prof_wn, prof_we, prof_wd
        has_wind = any(v != 0.0 for v in (*prof_wn, *prof_we, *prof_wd))

    atmosphere_kwargs: Dict[str, Any] = {}
    if legacy_layers is not None and legacy_config is not None:
        initialization = legacy_config.get("reference_initialization")
        if not isinstance(initialization, dict):
            raise AtmosphereProfileError(
                f"legacy atmosphere profile {profile_id!r} config requires reference_initialization"
            )
        reference_latitude_rad = float(initialization["launch_latitude_deg"]) * D2R
        if latitude_rad is not None and not math.isclose(
            latitude_rad,
            reference_latitude_rad,
            rel_tol=0.0,
            abs_tol=1.0e-10,
        ):
            raise AtmosphereProfileError(
                f"atmosphere profile {profile_id!r} is sealed for launch "
                f"latitude {initialization['launch_latitude_deg']} deg; got "
                f"{latitude_rad / D2R:.9f} deg"
            )
        resolved_latitude_rad = reference_latitude_rad
        coefficients = legacy_config.get("molecular_weight_coefficients")
        if not isinstance(coefficients, list) or len(coefficients) != 5:
            raise AtmosphereProfileError(
                f"legacy atmosphere profile {profile_id!r} config requires "
                "five molecular_weight_coefficients"
            )
        atmosphere_kwargs = {
            "legacy_layered_enabled": True,
            "legacy_geopotential_base_altitude_m": list(legacy_layers[0]),
            "legacy_base_temperature_K": list(legacy_layers[1]),
            "legacy_base_pressure_Pa": list(legacy_layers[2]),
            "legacy_molecular_weight_coeffs": [float(value) for value in coefficients],
            "legacy_earth_equatorial_radius_m": float(legacy_config["earth_equatorial_radius_m"]),
            "legacy_earth_polar_radius_m": float(legacy_config["earth_polar_radius_m"]),
            "legacy_max_geometric_altitude_m": float(legacy_config["max_geometric_altitude_m"]),
        }
    else:
        resolved_latitude_rad = (
            _DEFAULT_ATMOSPHERE_LATITUDE_RAD if latitude_rad is None else latitude_rad
        )

    return m13_py.atmosphere.AtmosphereModel(
        altitude_m=altitude_m,
        pressure_Pa=pressure_Pa,
        temperature_K=temperature_K,
        density_kg_m3=density_kg_m3,
        speed_of_sound_m_s=speed_of_sound_m_s,
        wind_north_m_s=wn if has_wind else None,
        wind_east_m_s=we if has_wind else None,
        wind_down_m_s=wd if has_wind else None,
        latitude_rad=resolved_latitude_rad,
        wind_table_enabled=has_wind,
        density_offset_frac=density_offset_frac,
        **atmosphere_kwargs,
    )


# J-R7.7.5.23 — Map wizard string → C++ FinLocation enum.
#
# The pybind binding exposes all three geometric values (Tail, Canard, Both).
# This classification selects physical geometry only; the signed Cnd/Cmd
# tables remain the sole control force/moment sign authority.
def _fin_location_to_cpp_enum(loc: Optional[str]):
    """Resolve wizard string → m13_py.aerodynamics.FinLocation enum value."""
    if loc == "canard":
        return m13_py.aerodynamics.FinLocation.Canard
    if loc == "both":
        return m13_py.aerodynamics.FinLocation.Both
    # 'tail' OR None ⇒ Tail
    return m13_py.aerodynamics.FinLocation.Tail


def _resolve_effective_fin_location(preset: RocketPreset) -> Optional[str]:
    """Return the per-airframe effective fin_location string.

    Priority:
      1. Topmost stage's `fin_location` when authored (multi-stage
         rockets typically mount control surfaces on the upper stage,
         so the topmost stage drives the airframe-level choice).
      2. Any stage's authored `fin_location` (first non-None, walking
         backwards).
      3. None — caller falls back to the C++ default (Tail).
    """
    if not preset.stages:
        return None
    # Walk from topmost (last) back to booster.
    for stage in reversed(preset.stages):
        if stage.fin_location:
            return stage.fin_location
    return None


# J-R7.31.26 (2026-05-25) — Map wizard string → C++ FinConfig enum.
#
# Closes Rule #16 G3 (per-stage fin_config wiring). Pre-fix the wizard
# wrote `stage.fin_config` ('X' or '+') through the wire to
# `StageOverrideSpec.fin_config` → `StagePreset.fin_config`, but the
# per-stage aero swap branches in `build_simulator_with_aero_report`
# passed only `fin_location` and `n_fins` to `_make_aero`. The
# `fin_config` reached the dead-code `effective_roll_phase` calc and
# was DROPPED on the floor — never reached any `AerodynamicsModel`
# constructor, even though pybind has accepted `fin_config` as a
# constructor kwarg since R3 (`jihad_py_module.cpp:1439`).
#
# Result in multi-stage rockets (e.g. booster=X + warhead=+): both
# stages built `AerodynamicsModel` with the SAME default FinConfig::X
# fin mixing matrix (`aerodynamics.cpp:433-441` does 0.25*(-c0-c1+c2+c3)
# pitch for X vs 0.5*(-c0+c2) for +). The operator's +-config warhead
# silently ran with X-config mixing — wrong pitch/yaw moments per fin
# deflection. This helper + the per-stage wiring below close the loop.
#
# @req SR-DSN-MULTISTAGE-AERO-001 Rule #16 G3 closure
def _fin_config_to_cpp_enum(cfg: Optional[str]):
    """Resolve wizard string → m13_py.aerodynamics.FinConfig enum value.

    Accepts:
      'X' / 'x'         → FinConfig.X (45° diagonal, default)
      '+' / 'Plus'      → FinConfig.Plus (axis-aligned cardinal)
      None / unknown    → FinConfig.X (legacy default, bit-exact)
    """
    if cfg in ("+", "Plus", "plus"):
        return m13_py.aerodynamics.FinConfig.Plus
    return m13_py.aerodynamics.FinConfig.X


def _resolve_effective_fin_config(preset: RocketPreset) -> Optional[str]:
    """Return the per-airframe effective fin_config string.

    Mirrors `_resolve_effective_fin_location` (J-R7.7.5.23) — topmost
    stage wins because multi-stage rockets typically mount control
    fins on the upper stage. Returns None when no stage authored a
    config; the caller falls back to the C++ default (X).

    @req SR-DSN-MULTISTAGE-AERO-001 Rule #16 G3 closure
    """
    if not preset.stages:
        return None
    for stage in reversed(preset.stages):
        fc = getattr(stage, "fin_config", None)
        if fc:
            return fc
    return None


def _wing_cn_at(wing: Optional[Any], mach: float, alpha_deg: float, d_ref_m: float) -> float:
    """ΔCN (ref S_ref) from the wing at one (Mach, alpha) grid point.

    WING_LIFTING_SURFACE_MODELING_PLAN.md Phase D. Delegates to the C++
    lifting-surface SSOT (``wing_cn_increment``) so the synthetic + catalog
    aero grids carry the SAME wing lift the static-margin CP roll-up uses
    (Rule #23). Returns 0.0 when there is no wing (bit-exact wingless).
    """
    if wing is None:
        return 0.0
    return float(
        m13_py.design.wing_cn_increment(
            wing, float(mach), math.radians(float(alpha_deg)), float(d_ref_m)
        )
    )


def _wing_ca_at(wing: Optional[Any], mach: float, alpha_deg: float, d_ref_m: float) -> float:
    """ΔCA (ref S_ref) — wing induced drag at one (Mach, alpha) grid point."""
    if wing is None:
        return 0.0
    return float(
        m13_py.design.wing_ca_increment(
            wing, float(mach), math.radians(float(alpha_deg)), float(d_ref_m)
        )
    )


def _wing_cm_at(
    wing: Optional[Any], mach: float, alpha_deg: float, d_ref_m: float, x_cg_m: float
) -> float:
    """ΔCm about the CG from the wing's lift at one (Mach, alpha) grid point.

    Completes the wing model so LIFT and MOMENT are consistent (a wing that
    makes lift also makes a pitch moment — omitting it left the sim trimming the
    airframe with body-only stiffness against a wing-inclusive lift, the
    J-CAH.FIX root cause). The wing's normal force ΔCN (which already includes
    its mounting incidence, wing_cn_increment) acts at the wing centre of
    pressure x_cp; the moment about the vehicle CG is ΔCN·(x_cg − x_cp)/d_ref,
    nose-up positive — the same Barrowman convention as the body+tail Cm grid.
    wing=None ⇒ 0 ⇒ bit-exact wingless (Rule #20).
    """
    if wing is None or not math.isfinite(x_cg_m) or d_ref_m <= 0.0:
        return 0.0
    dcn = float(
        m13_py.design.wing_cn_increment(
            wing, float(mach), math.radians(float(alpha_deg)), float(d_ref_m)
        )
    )
    x_cp = float(
        m13_py.design.wing_contribution(wing, float(mach), float(d_ref_m)).x_cp_m_from_nose
    )
    return dcn * (x_cg_m - x_cp) / d_ref_m


# Representative cruise Mach for the (constant) wing-incidence CN0/CM0 offsets.
# A fixed-incidence wing's zero-alpha lift scales with CN_alpha(Mach); the aero
# config carries a single constant, so it is evaluated at the subsonic cruise
# band where a winged cruise/anti-ship missile actually flies (~Mach 0.8).
_WING_INCIDENCE_REF_MACH = 0.80


def _wing_incidence_offsets(
    wing: Optional[Any], d_ref_m: float, x_cg_m: float
) -> Tuple[float, float]:
    """(CN0, CM0) zero-alpha offsets from the wing mounting INCIDENCE.

    The fixed-incidence wing makes lift at body alpha = 0 — an ASYMMETRIC term
    the symmetric |alpha| CN table cannot carry (it would jump at alpha = 0).
    These constants are added to the TOTAL CN/CM after the sign logic
    (AerodynamicsConfig.wing_cn0_incidence / wing_cm0_incidence, J-CAH.FIX). CN0
    is already signed for the sim convention (lift-up < 0). CM0 is the moment of
    that lift about the CG. wing=None / incidence=0 ⇒ (0, 0) ⇒ bit-exact (#20).
    """
    if wing is None or not math.isfinite(x_cg_m) or d_ref_m <= 0.0:
        return 0.0, 0.0
    cn0 = float(m13_py.design.wing_incidence_cn0(wing, _WING_INCIDENCE_REF_MACH, float(d_ref_m)))
    x_cp = float(
        m13_py.design.wing_contribution(
            wing, _WING_INCIDENCE_REF_MACH, float(d_ref_m)
        ).x_cp_m_from_nose
    )
    # Moment of the incidence lift about the CG, in the same final-CM convention
    # as the runtime moment transfer (ΔCM = -CN·(x_cg - x_cp)/d_ref).
    cm0 = -cn0 * (x_cg_m - x_cp) / d_ref_m
    return cn0, cm0


def _inject_wing_into_grid(
    wing: Optional[Any],
    mach_axis: List[float],
    alpha_axis: List[float],
    cn_flat: List[float],
    ca_flat: List[float],
    cm_flat: List[float],
    d_ref_m: float,
    x_cg_m: float,
) -> Tuple[List[float], List[float], List[float]]:
    """Add the wing CN/CA/CM increment onto a row-major (Mach × alpha) grid.

    Returns NEW lists (the originals are untouched). When ``wing`` is None the
    inputs are returned verbatim ⇒ bit-exact wingless (Rule #20). The CM
    injection (J-CAH.FIX) makes the wing model self-consistent: the same lift
    that is added to CN now also produces its pitch moment about the CG in CM,
    so the trim physics match the lift physics.
    """
    if wing is None:
        return cn_flat, ca_flat, cm_flat
    cn_out = list(cn_flat)
    ca_out = list(ca_flat)
    cm_out = list(cm_flat)
    k = 0
    for mi in mach_axis:
        for aj in alpha_axis:
            cn_out[k] += _wing_cn_at(wing, mi, aj, d_ref_m)
            ca_out[k] += _wing_ca_at(wing, mi, aj, d_ref_m)
            cm_out[k] += _wing_cm_at(wing, mi, aj, d_ref_m, x_cg_m)
            k += 1
    return cn_out, ca_out, cm_out


def _damping_units_enum(value: str):
    """Map the catalog wire value onto the native closed enum, fail-loud."""

    if value == "per_radian":
        return m13_py.aerodynamics.DampingUnits.PerRad
    if value == "per_degree":
        return m13_py.aerodynamics.DampingUnits.PerDeg
    raise ValueError(
        f"unsupported damping_units={value!r}; expected 'per_radian' or "
        "'per_degree'"
    )


def _low_mach_policy_enum(value: str):
    """Map the catalog low-Mach contract onto the native closed enum."""

    if value == "hold_lowest_slice":
        return m13_py.aerodynamics.LowMachTablePolicy.HoldLowestSlice
    if value == "linear_extrapolate_first_interval":
        return (
            m13_py.aerodynamics.LowMachTablePolicy
            .LinearExtrapolateFirstInterval
        )
    raise ValueError(
        f"unsupported low_mach_policy={value!r}; expected "
        "'hold_lowest_slice' or 'linear_extrapolate_first_interval'"
    )


def _static_alpha_policy_enum(value: str):
    """Map the catalog static-alpha boundary contract onto the native enum."""

    if value == "hold_authored_envelope":
        return (
            m13_py.aerodynamics.StaticAlphaTablePolicy
            .HoldAuthoredEnvelope
        )
    if value == "linear_extrapolate_boundary_intervals":
        return (
            m13_py.aerodynamics.StaticAlphaTablePolicy
            .LinearExtrapolateBoundaryIntervals
        )
    raise ValueError(
        f"unsupported static_alpha_policy={value!r}; expected "
        "'hold_authored_envelope' or "
        "'linear_extrapolate_boundary_intervals'"
    )


def _force_application_policy_enum(value: str):
    """Map coefficient-to-force application semantics onto the native enum."""

    if value == "crossflow_energy_guard":
        return (
            m13_py.aerodynamics.ForceApplicationPolicy
            .CrossflowEnergyGuard
        )
    if value == "direct_body_coefficients":
        return (
            m13_py.aerodynamics.ForceApplicationPolicy
            .DirectBodyCoefficients
        )
    raise ValueError(
        f"unsupported force_application_policy={value!r}; expected "
        "'crossflow_energy_guard' or 'direct_body_coefficients'"
    )


def _sideslip_angle_policy_enum(value: str):
    """Map the catalog's beta definition onto the native closed enum."""

    if value == "three_dimensional_velocity":
        return (
            m13_py.aerodynamics.SideslipAnglePolicy
            .ThreeDimensionalVelocity
        )
    if value == "axial_yaw_plane":
        return m13_py.aerodynamics.SideslipAnglePolicy.AxialYawPlane
    raise ValueError(
        f"unsupported sideslip_angle_policy={value!r}; expected "
        "'three_dimensional_velocity' or 'axial_yaw_plane'"
    )


def _moment_reference_point_for_aero(
    preset: RocketPreset,
) -> Optional[float]:
    """Resolve the typed coefficient-moment reference contract.

    ``fixed_reference_station`` preserves the generic modern model: the
    authored coefficients are transferred from a fixed reduction station to
    the live CG. ``coefficient_about_live_cg`` declares that the source deck
    already supplies the moment about the live CG, so passing ``None`` is the
    existing native instruction to omit a second transfer.
    """

    semantics = preset.moment_reference_semantics
    if semantics == "coefficient_about_live_cg":
        if preset.moment_reference_point_m is not None:
            raise ValueError(
                "coefficient_about_live_cg forbids moment_reference_point_m"
            )
        return None
    if semantics != "fixed_reference_station":
        raise ValueError(
            f"unsupported moment_reference_semantics={semantics!r}; expected "
            "'fixed_reference_station' or 'coefficient_about_live_cg'"
        )
    if preset.moment_reference_point_m is not None:
        return float(preset.moment_reference_point_m)
    if preset.xcg_full_nominal_catalog > 0.0:
        return float(preset.xcg_full_nominal_catalog)
    return float(preset.xcg_full)


def _ca_reynolds_coordinate_enum(value: str):
    """Map the CA table's third-axis contract onto the native closed enum."""

    if value == "dimensionless":
        return m13_py.aerodynamics.CAReynoldsCoordinate.Dimensionless
    if value == "rho_velocity_over_mu_per_m":
        return (
            m13_py.aerodynamics.CAReynoldsCoordinate
            .RhoVelocityOverMuPerMeter
        )
    raise ValueError(
        f"unsupported ca_reynolds_coordinate={value!r}; expected "
        "'dimensionless' or 'rho_velocity_over_mu_per_m'"
    )


def _ca_angle_policy_enum(value: str):
    """Map the CA lookup-angle contract onto the native closed enum."""

    if value == "total_angle":
        return m13_py.aerodynamics.CAAnglePolicy.TotalAngle
    if value == "pitch_plane_alpha":
        return m13_py.aerodynamics.CAAnglePolicy.PitchPlaneAlpha
    raise ValueError(
        f"unsupported ca_angle_policy={value!r}; expected "
        "'total_angle' or 'pitch_plane_alpha'"
    )


def _damping_rate_reference_enum(value: str):
    """Map the authored body-rate frame onto the native closed enum."""

    if value == "coordinate_relative":
        return m13_py.aerodynamics.DampingRateReference.CoordinateRelative
    if value == "inertial":
        return m13_py.aerodynamics.DampingRateReference.Inertial
    raise ValueError(
        f"unsupported damping_rate_reference={value!r}; expected "
        "'coordinate_relative' or 'inertial'"
    )


def _synthetic_aero(
    preset: RocketPreset,
    *,
    apply_high_mach_correction: bool = False,
    high_mach_cone_half_angle_deg: float = 12.0,
    ca_multiplier: float = 1.0,
    cn_multiplier: float = 1.0,  # J-MC.15-PHASE16-K
    cm_multiplier: float = 1.0,  # J-MC.15-PHASE16-K
    # J-MC.AERO.TIER2.WIRE (2026-06-07) — 10 new aero MC dispersion multipliers
    # (Phase 16 K Tier-2). All default to 1.0 (or 0.0 for the additive
    # CP_shift_m) so every pre-J-MC.AERO.TIER2.WIRE caller stays bit-exact
    # (Rule #20). Wired through to AerodynamicsModel(...) below.
    cy_multiplier: float = 1.0,
    clp_multiplier: float = 1.0,
    cnr_multiplier: float = 1.0,
    cn_delta_multiplier: float = 1.0,
    cm_delta_multiplier: float = 1.0,
    cp_shift_m: float = 0.0,
    magnus_multiplier: float = 1.0,
    base_drag_multiplier: float = 1.0,
    compressibility_multiplier: float = 1.0,
    fin_effectiveness_multiplier: float = 1.0,
    fin_location: Optional[str] = None,
    n_fins: int = 4,
    fin_config: Optional[str] = None,
    cn_delta: Optional[Any] = None,
    cm_delta: Optional[Any] = None,
    wing: Optional[Any] = None,
    # J-CATALOG-WIRE.1.DAMPING (2026-06-08) — damping interpolators reach
    # the synthetic fall-back too. None defaults preserve byte-exact
    # backward compat (the C++ ctor falls back to scalar defaults).
    cmq: Optional[Any] = None,
    cnq: Optional[Any] = None,
    clp: Optional[Any] = None,
    clnr: Optional[Any] = None,
    cyr: Optional[Any] = None,
    # J-CATALOG-WIRE.3.ROLL-AERO (2026-06-08) — roll-moment 3-D
    # interpolator from `_resolve_roll_aero_interpolator`. None ⇒
    # C++ ctor falls back to `cll_roll = std::nullopt` ⇒ Rule #20
    # bit-exact pre-J-CATALOG-WIRE.3 (no roll moment from roll fins).
    cll_roll: Optional[Any] = None,
    cd_delta: Optional[Any] = None,
    cll_delta_2d: Optional[Any] = None,
    ch_delta_2d: Optional[Any] = None,
    # J-CATALOG-WIRE.4.CA-3D (2026-06-08) — Reynolds-aware CA pair from
    # `_resolve_ca_3d_pair`. When BOTH provided, AerodynamicsModel
    # switches to mode B (motor on/off — CA_motor_multiplier suppressed
    # in the C++ side per aerodynamics.hpp:87-92); when only motor_on
    # is provided, mode A (single 3-D table + CA_motor_multiplier
    # active). When BOTH are None (default), the synthetic 2-D CA grid
    # remains the source of truth (Rule #20 bit-exact for every direct
    # caller — pre-J-CATALOG-WIRE.4 behaviour preserved).
    ca_3d_motor_on: Optional[Any] = None,
    ca_3d_motor_off: Optional[Any] = None,
    launcher_support_caa: Optional[Any] = None,
) -> "m13_py.aerodynamics.AerodynamicsModel":
    """Synthetic ballistic aero model — analytical fall-back when no real
    grid is available on disk and no override is supplied via the API.

    The ``ca_multiplier`` knob lets callers compound ``frame_material`` +
    ``RunRequest.ca_multiplier`` onto the synthetic Cd grid; defaults to
    1.0 for backward compatibility with every pre-J-AER-OVR caller.

    J-R7.31.26 — ``fin_config`` (X / +) reaches the C++ fin mixing
    matrix (`aerodynamics.cpp:433-441`). Default None ⇒ FinConfig.X
    (bit-exact pre-J-R7.31.26 path).
    """
    mach = [0.5, 1.0, 1.5, 2.0, 3.0, 5.0]
    alpha = [0.0, 5.0, 10.0, 15.0, 20.0]

    def grid(fn):
        return np.array([[fn(m, a) for a in alpha] for m in mach]).flatten().tolist()

    # WING_LIFTING_SURFACE_MODELING_PLAN.md Phase D — fold the wing's lift
    # (ΔCN) + induced drag (ΔCA) onto the synthetic body grid. wing=None ⇒
    # the increments are exactly 0 ⇒ bit-exact wingless (Rule #20).
    ca = grid(
        lambda m, a: (
            0.30
            + 0.20 * math.exp(-((m - 1.0) ** 2) / 0.5)
            - 0.002 * a
            + _wing_ca_at(wing, m, a, preset.D_body)
        )
    )
    cn = grid(lambda m, a: 0.05 * a * (1.5 - 0.1 * m) + _wing_cn_at(wing, m, a, preset.D_body))
    # J-CAH.FIX — the wing's pitch moment about the CG (consistent with the lift
    # added to cn above); wing=None ⇒ +0 ⇒ bit-exact wingless (Rule #20).
    cm = grid(
        lambda m, a: (
            -0.04 * a * (1.5 - 0.05 * m) + _wing_cm_at(wing, m, a, preset.D_body, preset.xcg_full)
        )
    )
    wing_cn0, wing_cm0 = _wing_incidence_offsets(wing, preset.D_body, preset.xcg_full)

    # J-CATALOG-WIRE.4.CA-3D (2026-06-08) — Reynolds-aware CA pair
    # takes priority over the synthetic 2-D CA grid when supplied: the
    # C++ AerodynamicsConfig.ca becomes the 3-D motor-on interpolator,
    # ca_motor_off (mode-B switch) is set when both tables are present,
    # and ca_has_reynolds=True engages the C++ Reynolds-axis lookup.
    # ca_3d_motor_on=None ⇒ keep the synthetic 2-D path (Rule #20
    # bit-exact for every pre-J-CATALOG-WIRE.4 caller).
    if ca_3d_motor_on is not None:
        _ca_interp = ca_3d_motor_on
        _ca_motor_off = ca_3d_motor_off  # None when only motor_on is present
        _ca_has_re = True
    else:
        _ca_interp = m13_py.aerodynamics.BoundedGridInterpolator([mach, alpha], ca)
        _ca_motor_off = None
        _ca_has_re = False

    return m13_py.aerodynamics.AerodynamicsModel(
        S_ref=preset.S_ref,
        L_ref=preset.L_ref,
        D_body=preset.D_body,
        ca=_ca_interp,
        ca_has_reynolds=_ca_has_re,
        ca_reynolds_coordinate=_ca_reynolds_coordinate_enum(
            preset.ca_reynolds_coordinate
        ),
        ca_angle_policy=_ca_angle_policy_enum(preset.ca_angle_policy),
        ca_motor_off=_ca_motor_off,
        launcher_support_caa=launcher_support_caa,
        cn=m13_py.aerodynamics.BoundedGridInterpolator([mach, alpha], cn),
        cm=m13_py.aerodynamics.BoundedGridInterpolator([mach, alpha], cm),
        # J-HMA-XOVER (root-cause fix) — move the modified-Newtonian blend
        # cross-over from the legacy fleet-wide Mach 5 to THIS table's own
        # upper Mach bound (max(mach)), so the correction takes over exactly
        # where the supersonic table stops being valid instead of letting a
        # low-Mach table silently edge-clamp up to Mach 5. ``None`` when the
        # correction is off ⇒ C++ keeps the legacy 5.0 (no-op, Rule #20).
        mach_high_correction_crossover=(float(max(mach)) if apply_high_mach_correction else None),
        # J-CATALOG-WIRE.1.DAMPING (2026-06-08) — damping interpolators
        # forwarded to AerodynamicsConfig.{cmq,cnq,clp,clnr,cyr}. None ⇒
        # scalar `CMq_default`/`Cnq_default`/`Clp_default` fallback in the
        # C++ ctor (Rule #20 bit-exact for every synthetic caller).
        cmq=cmq,
        cnq=cnq,
        clp=clp,
        clnr=clnr,
        cyr=cyr,
        cn_delta=cn_delta,
        cm_delta=cm_delta,
        # J-CATALOG-WIRE.3.ROLL-AERO (2026-06-08) — roll-moment 3-D
        # interpolator threaded to AerodynamicsConfig.cll_roll. None ⇒
        # std::nullopt in C++ ctor (Rule #20 bit-exact for every
        # synthetic-aero caller).
        cll_roll=cll_roll,
        cd_delta=cd_delta,
        cll_delta_2d=cll_delta_2d,
        ch_delta_2d=ch_delta_2d,
        compute_fin_drag=cd_delta is not None,
        damping_units=_damping_units_enum(preset.damping_units),
        damping_rate_reference=_damping_rate_reference_enum(
            preset.damping_rate_reference
        ),
        low_mach_table_policy=_low_mach_policy_enum(preset.low_mach_policy),
        static_alpha_table_policy=_static_alpha_policy_enum(
            preset.static_alpha_policy
        ),
        sideslip_angle_policy=_sideslip_angle_policy_enum(
            preset.sideslip_angle_policy
        ),
        force_application_policy=_force_application_policy_enum(
            preset.force_application_policy
        ),
        CA_multiplier=float(ca_multiplier),
        CN_multiplier=float(cn_multiplier),  # J-MC.15-PHASE16-K
        CM_multiplier=float(cm_multiplier),  # J-MC.15-PHASE16-K
        # J-MC.AERO.TIER2.WIRE (2026-06-07) — Phase 16 K Tier-2 multipliers
        # reach AerodynamicsConfig. Magnus_multiplier is captured-but-inert
        # here (Magnus moment lives in SpinStabilizationModel — wired
        # separately by J-MC.AERO.TIER2.MAGNUS-WIRE). The other 9 multiply
        # the body / fin / drag terms in AerodynamicsModel::compute_state.
        CY_multiplier=float(cy_multiplier),
        Clp_multiplier=float(clp_multiplier),
        Cnr_multiplier=float(cnr_multiplier),
        CN_delta_multiplier=float(cn_delta_multiplier),
        CM_delta_multiplier=float(cm_delta_multiplier),
        CP_shift_m=float(cp_shift_m),
        Magnus_multiplier=float(magnus_multiplier),
        base_drag_multiplier=float(base_drag_multiplier),
        compressibility_multiplier=float(compressibility_multiplier),
        fin_effectiveness_multiplier=float(fin_effectiveness_multiplier),
        wing_cn0_incidence=wing_cn0,
        wing_cm0_incidence=wing_cm0,
        apply_high_mach_correction=apply_high_mach_correction,
        high_mach_cone_half_angle_deg=high_mach_cone_half_angle_deg,
        fin_location=_fin_location_to_cpp_enum(fin_location),
        n_fins=n_fins,
        fin_config=_fin_config_to_cpp_enum(fin_config),
        moment_reference_point=_moment_reference_point_for_aero(preset),
    )


def _aero_from_grid(
    preset: RocketPreset,
    *,
    mach_axis: List[float],
    alpha_axis: List[float],
    ca_flat: List[float],
    cn_flat: List[float],
    cm_flat: List[float],
    apply_high_mach_correction: bool = False,
    high_mach_cone_half_angle_deg: float = 12.0,
    ca_multiplier: float = 1.0,
    cn_multiplier: float = 1.0,  # J-MC.15-PHASE16-K
    cm_multiplier: float = 1.0,  # J-MC.15-PHASE16-K
    # J-MC.AERO.TIER2.WIRE (2026-06-07) — Phase 16 K Tier-2 multipliers
    # (10 new dimensions). Defaults keep every pre-J-MC.AERO.TIER2.WIRE
    # caller bit-exact (Rule #20). Magnus is captured-but-inert here.
    cy_multiplier: float = 1.0,
    clp_multiplier: float = 1.0,
    cnr_multiplier: float = 1.0,
    cn_delta_multiplier: float = 1.0,
    cm_delta_multiplier: float = 1.0,
    cp_shift_m: float = 0.0,
    magnus_multiplier: float = 1.0,
    base_drag_multiplier: float = 1.0,
    compressibility_multiplier: float = 1.0,
    fin_effectiveness_multiplier: float = 1.0,
    fin_location: Optional[str] = None,
    n_fins: int = 4,
    fin_config: Optional[str] = None,
    cn_delta: Optional[Any] = None,
    cm_delta: Optional[Any] = None,
    wing: Optional[Any] = None,
    # J-CATALOG-WIRE.1.DAMPING (2026-06-08) — 5 damping interpolators from
    # `_resolve_damping_interpolators`. All None defaults ⇒ C++ ctor falls
    # back to scalar `CMq_default`/`Cnq_default`/`Clp_default` defaults
    # (Rule #20 bit-exact for every pre-J-CATALOG-WIRE.1.DAMPING caller).
    cmq: Optional[Any] = None,
    cnq: Optional[Any] = None,
    clp: Optional[Any] = None,
    clnr: Optional[Any] = None,
    cyr: Optional[Any] = None,
    # J-CATALOG-WIRE.3.ROLL-AERO (2026-06-08) — roll-moment 3-D
    # interpolator (Mach × alpha × def_roll → Cll) threaded to
    # AerodynamicsConfig.cll_roll. None default ⇒ C++ ctor falls back to
    # `std::nullopt` ⇒ pre-J-CATALOG-WIRE.3 behaviour (no roll moment
    # from roll fins). Rule #20 bit-exact.
    cll_roll: Optional[Any] = None,
    cd_delta: Optional[Any] = None,
    cll_delta_2d: Optional[Any] = None,
    ch_delta_2d: Optional[Any] = None,
    # J-CATALOG-WIRE.4.CA-3D (2026-06-08) — Reynolds-aware 3-D CA pair
    # (Mach × alpha × Reynolds → CA). When BOTH supplied, AerodynamicsModel
    # switches to mode B (motor on/off — CA_motor_multiplier suppressed
    # per aerodynamics.hpp:87-92); when only motor_on is supplied, mode
    # A (single 3-D table). When BOTH are None (default), the catalog
    # 2-D CA grid stays the source of truth (Rule #20 bit-exact for
    # every pre-J-CATALOG-WIRE.4 caller).
    ca_3d_motor_on: Optional[Any] = None,
    ca_3d_motor_off: Optional[Any] = None,
    launcher_support_caa: Optional[Any] = None,
) -> "m13_py.aerodynamics.AerodynamicsModel":
    """Build an ``AerodynamicsModel`` from a pre-validated rectangular grid.

    Both ``ca_flat`` / ``cn_flat`` / ``cm_flat`` are the row-major
    flattening of a Mach-major × alpha grid (``len(mach_axis) ×
    len(alpha_axis)`` long). The C++ ``BoundedGridInterpolator`` is the
    runtime path; this Python factory is one-shot at simulator
    construction.

    J-R7.31.26 — ``fin_config`` (X / +) reaches the C++ fin mixing
    matrix. Default None ⇒ FinConfig.X (bit-exact pre-J-R7.31.26 path).

    J-CATALOG-WIRE.1.DAMPING — ``cmq``/``cnq``/``clp``/``clnr``/``cyr``
    are optional 2-D ``BoundedGridInterpolator`` instances built from
    the catalog's ``damping_coeffs.csv``. When None (default) the C++
    ctor uses its scalar defaults, preserving byte-exact backward compat
    for every pre-J-CATALOG-WIRE.1.DAMPING caller.

    @req SR-AER-OVR-001 SR-DSN-MULTISTAGE-AERO-001 Rule #16 G3 closure
    """
    # WING_LIFTING_SURFACE_MODELING_PLAN.md Phase D — the catalog rocket
    # (e.g. lrasm) gets its body CN/CA from the CSV; add the wing's lifting-
    # surface ΔCN + induced ΔCA onto the same grid so the winged airframe
    # actually flies with the extra lift (Rule #16). wing=None ⇒ untouched
    # grid ⇒ bit-exact for every wingless catalog rocket (Rule #20).
    cn_flat, ca_flat, cm_flat = _inject_wing_into_grid(
        wing,
        list(mach_axis),
        list(alpha_axis),
        list(cn_flat),
        list(ca_flat),
        list(cm_flat),
        preset.D_body,
        preset.xcg_full,
    )
    wing_cn0, wing_cm0 = _wing_incidence_offsets(wing, preset.D_body, preset.xcg_full)
    # J-CATALOG-WIRE.4.CA-3D (2026-06-08) — Reynolds-aware CA pair
    # takes priority over the catalog's 2-D CA grid when supplied: the
    # C++ AerodynamicsConfig.ca becomes the 3-D motor-on interpolator,
    # ca_motor_off (mode-B switch) is set when both are present, and
    # ca_has_reynolds=True engages the C++ Reynolds-axis lookup. When
    # only the 2-D CA is available (ca_3d_motor_on=None), the legacy
    # path is preserved bit-exact (Rule #20).
    if ca_3d_motor_on is not None:
        _ca_interp = ca_3d_motor_on
        _ca_motor_off = ca_3d_motor_off  # None when only motor_on is wired
        _ca_has_re = True
    else:
        _ca_interp = m13_py.aerodynamics.BoundedGridInterpolator(
            [list(mach_axis), list(alpha_axis)], list(ca_flat)
        )
        _ca_motor_off = None
        _ca_has_re = False

    return m13_py.aerodynamics.AerodynamicsModel(
        S_ref=preset.S_ref,
        L_ref=preset.L_ref,
        D_body=preset.D_body,
        ca=_ca_interp,
        ca_has_reynolds=_ca_has_re,
        ca_reynolds_coordinate=_ca_reynolds_coordinate_enum(
            preset.ca_reynolds_coordinate
        ),
        ca_angle_policy=_ca_angle_policy_enum(preset.ca_angle_policy),
        ca_motor_off=_ca_motor_off,
        launcher_support_caa=launcher_support_caa,
        cn=m13_py.aerodynamics.BoundedGridInterpolator(
            [list(mach_axis), list(alpha_axis)], list(cn_flat)
        ),
        cm=m13_py.aerodynamics.BoundedGridInterpolator(
            [list(mach_axis), list(alpha_axis)], list(cm_flat)
        ),
        # J-HMA-XOVER (root-cause fix) — move the modified-Newtonian blend
        # cross-over from the legacy fleet-wide Mach 5 to THIS table's own
        # upper Mach bound (max(mach_axis)), so the correction takes over
        # exactly where the supersonic table stops being valid instead of
        # letting a Mach-3/4 table silently edge-clamp up to Mach 5. ``None``
        # when the correction is off ⇒ C++ keeps the legacy 5.0 (no-op,
        # Rule #20 bit-exact for every pre-fix caller).
        mach_high_correction_crossover=(
            float(max(mach_axis)) if apply_high_mach_correction else None
        ),
        # J-CATALOG-WIRE.1.DAMPING (2026-06-08) — 5 damping interpolators
        # threaded into the AerodynamicsConfig.{cmq,cnq,clp,clnr,cyr}
        # fields. ``None`` ⇒ scalar `CMq_default`/`Cnq_default`/`Clp_default`
        # fallback in the C++ ctor (Rule #20 bit-exact).
        cmq=cmq,
        cnq=cnq,
        clp=clp,
        clnr=clnr,
        cyr=cyr,
        cn_delta=cn_delta,
        cm_delta=cm_delta,
        # J-CATALOG-WIRE.3.ROLL-AERO (2026-06-08) — roll-moment 3-D
        # interpolator from `_resolve_roll_aero_interpolator`. None ⇒
        # std::nullopt in C++ ctor ⇒ no aerodynamic roll moment from
        # roll fins (Rule #20 bit-exact for every pre-wire caller).
        cll_roll=cll_roll,
        cd_delta=cd_delta,
        cll_delta_2d=cll_delta_2d,
        ch_delta_2d=ch_delta_2d,
        compute_fin_drag=cd_delta is not None,
        damping_units=_damping_units_enum(preset.damping_units),
        damping_rate_reference=_damping_rate_reference_enum(
            preset.damping_rate_reference
        ),
        low_mach_table_policy=_low_mach_policy_enum(preset.low_mach_policy),
        static_alpha_table_policy=_static_alpha_policy_enum(
            preset.static_alpha_policy
        ),
        sideslip_angle_policy=_sideslip_angle_policy_enum(
            preset.sideslip_angle_policy
        ),
        force_application_policy=_force_application_policy_enum(
            preset.force_application_policy
        ),
        CA_multiplier=float(ca_multiplier),
        CN_multiplier=float(cn_multiplier),  # J-MC.15-PHASE16-K
        CM_multiplier=float(cm_multiplier),  # J-MC.15-PHASE16-K
        # J-MC.AERO.TIER2.WIRE (2026-06-07) — Phase 16 K Tier-2 multipliers
        # reach AerodynamicsConfig for the catalog-CSV + wizard-override
        # aero paths. Magnus_multiplier is captured-but-inert here (see
        # _synthetic_aero comment for the rationale). Defaults keep every
        # existing run bit-exact (Rule #20).
        CY_multiplier=float(cy_multiplier),
        Clp_multiplier=float(clp_multiplier),
        Cnr_multiplier=float(cnr_multiplier),
        CN_delta_multiplier=float(cn_delta_multiplier),
        CM_delta_multiplier=float(cm_delta_multiplier),
        CP_shift_m=float(cp_shift_m),
        Magnus_multiplier=float(magnus_multiplier),
        base_drag_multiplier=float(base_drag_multiplier),
        compressibility_multiplier=float(compressibility_multiplier),
        fin_effectiveness_multiplier=float(fin_effectiveness_multiplier),
        wing_cn0_incidence=wing_cn0,
        wing_cm0_incidence=wing_cm0,
        apply_high_mach_correction=apply_high_mach_correction,
        high_mach_cone_half_angle_deg=high_mach_cone_half_angle_deg,
        fin_location=_fin_location_to_cpp_enum(fin_location),
        n_fins=n_fins,
        fin_config=_fin_config_to_cpp_enum(fin_config),
        moment_reference_point=_moment_reference_point_for_aero(preset),
    )


# ---------------------------------------------------------------------------
# J-R7.48 — Fin control-effectiveness loader (CN_delta, CM_delta).
#
# ROOT CAUSE this closes: the production `/api/runs` aero builder
# (`_make_aero` → `_aero_from_grid` / `_synthetic_aero`) NEVER loaded the
# `fin_deflection_coeffs.csv` table that ships next to every catalog rocket,
# so the `AerodynamicsModel`'s `cn_delta` / `cm_delta` interpolators stayed
# `std::nullopt` → `get_fin_effectiveness` returned 0 → fin deflections
# produced ZERO control moment. Every closed-loop guided run on every catalog
# rocket was silently inert (the autopilot saturated the fins, the 6-DOF
# ignored them, the trajectory was bit-identical to ballistic). This is the
# converse of the C++ `rocket_simulator_factory.hpp` 5b block, which DID load
# the table — the Python production path simply never mirrored it.
#
# Format (2-D, the fleet standard — mirrors fin_deflection_coeffs.hpp):
#     Mach,delta_deg,Cnd,Cmd
#     0.1,0,0,0
#     0.1,2,0.146,-0.531
#     ...
# The coefficients are the TOTAL fin contribution at that |deflection| (the
# aero applies sign via `pitch_sign = sign(delta)` — aerodynamics.cpp:458),
# so only positive deltas are tabulated. 3-D tables (Mach × alpha × delta)
# are not parsed here (no fleet rocket uses one yet); such a CSV is skipped
# and the run falls back to the inert-fin path (Rule #13 — explicit, logged).
#
# @req SR-DSN-FLEET-FACTORY-WIRE-002 Rule #16 Rule #23
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _FinDeflGrid:
    """Parsed 2-D fin control-effectiveness grid (Mach × delta_deg).

    J-CATALOG-WIRE.2.FIN-CL-CH (2026-06-08): extended with optional
    ``cl_d`` (roll moment per fin deflection, body axis) + ``ch_d``
    (hinge moment per fin deflection, body axis) when the source CSV
    is a 7-col tail-fin table. Both are
    ``None`` for the 19+ rockets shipping the 4-col canonical header,
    preserving Rule #20 bit-exact behaviour for every pre-J-CATALOG-WIRE.2
    consumer. The Cl_d slope (per-radian, least-squares through the
    origin) feeds BTT controller authority sizing; CH_d feeds servo
    torque sizing. Their full grids now reach the distinct C++
    ``cll_delta_2d`` + ``ch_delta_2d`` slots; ``cll_roll`` remains the
    separate 3-D roll-command table.
    """

    mach_axis: List[float]
    delta_axis_deg: List[float]
    cnd: List[float]  # row-major Mach-major × delta
    cmd: List[float]
    # J-CATALOG-WIRE.2.FIN-CL-CH (2026-06-08) — extended captures
    cl_d: Optional[List[float]] = None  # roll moment per fin deflection
    ch_d: Optional[List[float]] = None  # hinge moment per fin deflection

    def has_cl_d(self) -> bool:
        return self.cl_d is not None

    def has_ch_d(self) -> bool:
        return self.ch_d is not None


# ---------------------------------------------------------------------------
# Schema-tolerance aliases for the non-canonical fleet CSV headers
# (J-GS.5.2-CSV-SCHEMA-FOLLOWUP, 2026-06-02). The 4-col canonical header
# ``Mach,delta_deg,Cnd,Cmd`` is the SINGLE TRUTH every NEW rocket should ship;
# these aliases unlock 4 legacy / hand-authored fleet airframes whose CSVs
# were generated by an upstream tool that emitted different column names
# + occasionally a 3-D ``(Mach,alpha_deg,delta_deg,...)`` layout. Matching
# is case-insensitive against the lowercased header tokens.
#
# J-CATALOG-WIRE.2.FIN-CL-CH (2026-06-08) — added ``Cl_d`` / ``CH_d``
# column aliases. The Path B parser now harvests these when present so
# the BTT controller (Gehad1 + any future BTT airframe) gets access to
# the catalog's roll authority + hinge moment data instead of having
# the parser silently drop columns 5-6.
# ---------------------------------------------------------------------------
_DELTA_COLUMN_ALIASES = ("delta_deg", "def_deg", "def_pitch")
_CND_COLUMN_ALIASES = ("cnd", "cn_d", "cn_delta")
_CMD_COLUMN_ALIASES = ("cmd", "cm_d", "cm_delta")
_CLD_COLUMN_ALIASES = ("cld", "cl_d", "cl_delta")
_CHD_COLUMN_ALIASES = ("chd", "ch_d", "ch_delta")


def _load_fin_deflection_coeffs_csv(csv_path: Path) -> _FinDeflGrid:
    """Parse a 2-D ``fin_deflection_coeffs.csv`` into a ``_FinDeflGrid``.

    Two parse paths, tried in order so the canonical-header rockets stay
    bit-exact (Rule #20):

      PATH A — STRICT 4-col canonical (``Mach,delta_deg,Cnd,Cmd``). This
      is the ONLY path the 19+ pre-J-GS.5.2 working rockets exercise;
      verbatim semantics preserved.

      PATH B — SCHEMA-TOLERANT (J-GS.5.2-CSV-SCHEMA-FOLLOWUP, 2026-06-02).
      Used ONLY when the canonical header doesn't match. Accepts:
        * Case-insensitive header matching against canonical aliases.
        * Delta column under any of ``delta_deg`` / ``def_deg`` / ``def_pitch``.
        * Cn column under any of ``Cnd`` / ``Cn_d`` / ``Cn_delta`` (and
          uppercase / mixed-case variants).
        * Cm column under any of ``Cmd`` / ``Cm_d`` / ``Cm_delta``.
        * 5+ column 3-D tables ``(Mach, alpha_deg, delta_deg, Cn, Cm, ...)``
          with **alpha-mean collapse** (for each ``(mach, delta)`` pair, the
          Cn/Cm values are averaged across all tabulated alpha samples —
          the same Barrowman alpha-weak fin-effectiveness assumption the 19
          working synthetic-aero rockets ship today).
        * Trailing extra columns ``Cl_d`` (roll moment from pitch fin
          deflection — cross-coupling) + ``CH_d`` (hinge moment for
          servo sizing) on the 7-col tail-fin tables are now CAPTURED
          (J-CATALOG-WIRE.2.FIN-CL-CH, 2026-06-08): the values flow
          to the ``_FinDeflGrid.cl_d`` + ``ch_d`` fields under the
          same alpha-mean collapse the existing Cn/Cm extraction
          applies. The resolver builds matching C++ interpolators for
          runtime roll cross-coupling and per-fin servo-load telemetry.

    Always fails LOUD with ``ValueError`` (Rule #13) when the header / data
    cannot be parsed cleanly so the caller's ``except`` branch falls back
    to the inert-fin path rather than silently mis-reading columns. Comment
    + blank lines are skipped.

    Unlocked by Path B (J-GS.5.2-CSV-SCHEMA-FOLLOWUP, 2026-06-02):
    Alpha-dependent 5-column tables with upper/mixed-case CND/CMD,
    expanded 7-column tables with underscored Cn_d/Cm_d, and 5-column
    tables using the def_pitch alias. Two airframes flagged in the original
    ``gain-schedule-fleet-csv-schema-incompatible-airframes`` MOCK_DEBT
    entry (rocket_canard_single_ba_s + rocket_canard_single_Sa_r) already
    parse via Path A — that part of the MOCK_DEBT was a Rule #38
    stale-finding (the parser was already lenient on cols 2-3 names).
    """
    if not csv_path.is_file():
        raise FileNotFoundError(f"fin deflection CSV not found: {csv_path}")

    lines = _read_system_csv_lines(csv_path)

    header = [h.strip() for h in lines[0].split(",")]
    # J-R-CSV-ENV (2026-06-03) — Rule #32 entry-gate. Imperial-unit
    # headers (lbf / psi / fps / slug / …) are rejected BEFORE row
    # parsing on BOTH parse paths (strict + schema-tolerant) so an
    # ``Cn_d (per_psi)`` column cannot reach the runtime.
    _csv_envelope.detect_imperial_units(header, str(csv_path))
    if len(header) == 4 and header[0] == "Mach" and header[1] == "delta_deg":
        # PATH A — strict 4-col canonical (Rule #20 bit-exact for 19+ rockets)
        return _parse_strict_4col(csv_path, lines, header)
    # PATH B — schema-tolerant 5+ col / alias / alpha-mean collapse
    return _parse_schema_tolerant(csv_path, lines, header)


def _parse_strict_4col(
    csv_path: Path,
    lines: List[str],
    header: List[str],
) -> _FinDeflGrid:
    """Strict 4-col canonical parser (PATH A). Verbatim extraction of the
    pre-J-GS.5.2-CSV-SCHEMA-FOLLOWUP semantics; bit-exact for every rocket
    whose ``fin_deflection_coeffs.csv`` ships the canonical
    ``Mach,delta_deg,Cnd,Cmd`` header (Rule #20).

    J-R-CSV-ENV (2026-06-03) — Rule #32 cell-gate added on top of the
    legacy ``isfinite`` check. Per-cell envelope validation rejects
    out-of-range Mach / delta / Cnd / Cmd values (typos, unit errors)
    with a diagnostic message naming the field + envelope + offending
    line. Bit-exact for any row already within bounds.
    """
    points: Dict[Tuple[float, float], Tuple[float, float]] = {}
    for i, ln in enumerate(lines[1:]):
        line_no = i + 2  # 1-based, header at 1 in the comment-stripped view
        parts = ln.split(",")
        if len(parts) < 4:
            raise ValueError(f"{csv_path}:{line_no}: short row {ln!r}")
        try:
            mach_raw = float(parts[0])
            delta_raw = float(parts[1])
            cnd_raw = float(parts[2])
            cmd_raw = float(parts[3])
        except ValueError as exc:
            raise ValueError(f"{csv_path}:{line_no}: non-numeric row {ln!r}: {exc}") from exc
        # Per-cell envelope validation (Rule #32). Combines isfinite +
        # physical-envelope bounds from _csv_envelope.py.
        mach = _csv_envelope.require_mach(mach_raw, str(csv_path), line_no)
        delta = _csv_envelope.require_deflection_deg("delta_deg", delta_raw, str(csv_path), line_no)
        cnd = _csv_envelope.require_fin_eff("Cnd", cnd_raw, str(csv_path), line_no)
        cmd = _csv_envelope.require_fin_eff("Cmd", cmd_raw, str(csv_path), line_no)
        points[(mach, delta)] = (cnd, cmd)

    mach_axis = sorted({m for (m, _d) in points})
    delta_axis = sorted({d for (_m, d) in points})
    if len(mach_axis) < 2 or len(delta_axis) < 2:
        raise ValueError(
            f"{csv_path}: need ≥ 2 unique Mach + ≥ 2 unique delta; "
            f"got {len(mach_axis)} × {len(delta_axis)}"
        )
    if len(points) != len(mach_axis) * len(delta_axis):
        raise ValueError(
            f"{csv_path}: incomplete grid — {len(points)} rows for a "
            f"{len(mach_axis)}×{len(delta_axis)} table"
        )

    cnd_flat: List[float] = []
    cmd_flat: List[float] = []
    for m in mach_axis:  # row-major: Mach-major, delta varies fastest
        for d in delta_axis:
            cn_v, cm_v = points[(m, d)]
            cnd_flat.append(cn_v)
            cmd_flat.append(cm_v)
    # J-CATALOG-WIRE.2.FIN-CL-CH (2026-06-08): the strict 4-col path has
    # no Cl_d / CH_d columns by construction (the canonical 4-col header
    # is exactly Mach,delta_deg,Cnd,Cmd). All 19+ Path-A rockets get
    # ``cl_d=None`` + ``ch_d=None`` ⇒ Rule #20 bit-exact for every
    # pre-J-CATALOG-WIRE.2 consumer.
    return _FinDeflGrid(mach_axis, delta_axis, cnd_flat, cmd_flat, cl_d=None, ch_d=None)


def _parse_schema_tolerant(
    csv_path: Path,
    lines: List[str],
    header: List[str],
) -> _FinDeflGrid:
    """Schema-tolerant parser (PATH B, J-GS.5.2-CSV-SCHEMA-FOLLOWUP,
    2026-06-02). Handles non-canonical headers + 3-D ``(Mach,alpha,delta)``
    tables via alpha-mean collapse. See :func:`_load_fin_deflection_coeffs_csv`
    docstring for full contract."""
    lower_header = [h.lower() for h in header]

    try:
        mach_idx = lower_header.index("mach")
    except ValueError:
        raise ValueError(
            f"{csv_path}: schema-tolerant parser cannot find 'Mach' column in header {header}"
        )

    delta_idx: Optional[int] = None
    delta_name = ""
    for alias in _DELTA_COLUMN_ALIASES:
        if alias in lower_header:
            delta_idx = lower_header.index(alias)
            delta_name = header[delta_idx]
            break
    if delta_idx is None:
        raise ValueError(
            f"{csv_path}: schema-tolerant parser cannot find a delta "
            f"column (one of {_DELTA_COLUMN_ALIASES}) in header {header}"
        )

    cnd_idx = next(
        (lower_header.index(a) for a in _CND_COLUMN_ALIASES if a in lower_header),
        None,
    )
    cmd_idx = next(
        (lower_header.index(a) for a in _CMD_COLUMN_ALIASES if a in lower_header),
        None,
    )
    if cnd_idx is None or cmd_idx is None:
        raise ValueError(
            f"{csv_path}: schema-tolerant parser cannot find Cn "
            f"({_CND_COLUMN_ALIASES}) + Cm ({_CMD_COLUMN_ALIASES}) "
            f"columns in header {header}"
        )

    # J-CATALOG-WIRE.2.FIN-CL-CH (2026-06-08) — opportunistically harvest
    # Cl_d (roll moment per fin deflection — cross-coupling) + CH_d (hinge
    # moment per fin deflection — servo sizing) when present. Both default
    # None ⇒ Rule #20 bit-exact for every CSV that ships only Cn/Cm.
    cld_idx = next(
        (lower_header.index(a) for a in _CLD_COLUMN_ALIASES if a in lower_header),
        None,
    )
    chd_idx = next(
        (lower_header.index(a) for a in _CHD_COLUMN_ALIASES if a in lower_header),
        None,
    )

    # alpha-mean collapse path is active iff alpha_deg is present
    has_alpha = "alpha_deg" in lower_header

    # Bucket samples by (mach, delta) → list of (cn, cm[, cl, ch]) for
    # alpha-mean collapse. Cl_d / CH_d slots are None when the source
    # CSV omits them (Rule #20 bit-exact for the 19+ 4-col / 5-col
    # airframes that pre-date J-CATALOG-WIRE.2).
    buckets: Dict[
        Tuple[float, float],
        List[Tuple[float, float, Optional[float], Optional[float]]],
    ] = {}
    required_cols = (
        max(
            mach_idx,
            delta_idx,
            cnd_idx,
            cmd_idx,
            cld_idx if cld_idx is not None else 0,
            chd_idx if chd_idx is not None else 0,
        )
        + 1
    )
    for i, ln in enumerate(lines[1:]):
        line_no = i + 2  # 1-based, header at 1 in the comment-stripped view
        parts = ln.split(",")
        if len(parts) < required_cols:
            raise ValueError(
                f"{csv_path}:{line_no}: short row {ln!r} (need ≥ {required_cols} cols)"
            )
        try:
            mach_raw = float(parts[mach_idx])
            delta_raw = float(parts[delta_idx])
            cnd_raw = float(parts[cnd_idx])
            cmd_raw = float(parts[cmd_idx])
            cld_raw: Optional[float] = float(parts[cld_idx]) if cld_idx is not None else None
            chd_raw: Optional[float] = float(parts[chd_idx]) if chd_idx is not None else None
        except ValueError as exc:
            raise ValueError(f"{csv_path}:{line_no}: non-numeric row {ln!r}: {exc}") from exc
        # Per-cell envelope validation (Rule #32). Same envelopes as the
        # strict 4-col path — the parsing path is different but the
        # physical envelope is the same data, so the bounds are shared.
        mach = _csv_envelope.require_mach(mach_raw, str(csv_path), line_no)
        delta = _csv_envelope.require_deflection_deg(delta_name, delta_raw, str(csv_path), line_no)
        cnd = _csv_envelope.require_fin_eff(header[cnd_idx], cnd_raw, str(csv_path), line_no)
        cmd = _csv_envelope.require_fin_eff(header[cmd_idx], cmd_raw, str(csv_path), line_no)
        cld: Optional[float] = (
            _csv_envelope.require_fin_eff(header[cld_idx], cld_raw, str(csv_path), line_no)
            if cld_idx is not None and cld_raw is not None
            else None
        )
        chd: Optional[float] = (
            _csv_envelope.require_fin_eff(header[chd_idx], chd_raw, str(csv_path), line_no)
            if chd_idx is not None and chd_raw is not None
            else None
        )
        buckets.setdefault((mach, delta), []).append((cnd, cmd, cld, chd))

    # Alpha-mean collapse: for each (mach, delta) average across all alpha
    # samples (Barrowman alpha-weak assumption — same shape the 19 working
    # synthetic-aero rockets ship). If the source table has no alpha column
    # (4+ col header with non-canonical names), each bucket has 1 sample
    # so the "mean" is the identity. Cl_d / CH_d collapse the same way
    # when present (any-None ⇒ entire bucket reported as None).
    points: Dict[
        Tuple[float, float],
        Tuple[float, float, Optional[float], Optional[float]],
    ] = {}
    for key, samples in buckets.items():
        n = len(samples)
        cn_mean = sum(s[0] for s in samples) / n
        cm_mean = sum(s[1] for s in samples) / n
        cl_samples = [s[2] for s in samples if s[2] is not None]
        ch_samples = [s[3] for s in samples if s[3] is not None]
        cl_mean = (sum(cl_samples) / len(cl_samples)) if cl_samples else None
        ch_mean = (sum(ch_samples) / len(ch_samples)) if ch_samples else None
        points[key] = (cn_mean, cm_mean, cl_mean, ch_mean)

    mach_axis = sorted({m for (m, _d) in points})
    delta_axis = sorted({d for (_m, d) in points})
    if len(mach_axis) < 2 or len(delta_axis) < 2:
        suffix = " (after alpha-mean collapse)" if has_alpha else ""
        raise ValueError(
            f"{csv_path}: need ≥ 2 unique Mach + ≥ 2 unique delta{suffix}; "
            f"got {len(mach_axis)} × {len(delta_axis)}"
        )
    if len(points) != len(mach_axis) * len(delta_axis):
        suffix = " (after alpha-mean collapse)" if has_alpha else ""
        raise ValueError(
            f"{csv_path}: incomplete grid{suffix} — {len(points)} pts for a "
            f"{len(mach_axis)}×{len(delta_axis)} table"
        )

    cnd_flat: List[float] = []
    cmd_flat: List[float] = []
    # J-CATALOG-WIRE.2.FIN-CL-CH (2026-06-08) — Cl_d/CH_d are populated
    # ONLY when EVERY bucket reported a value. Partial coverage (some rows
    # in the CSV have Cl_d, others don't) is rejected as the table is
    # incomplete — Rule #13 fail-loud rather than a misleading flat with
    # filler zeros.
    cl_d_flat: Optional[List[float]] = [] if cld_idx is not None else None
    ch_d_flat: Optional[List[float]] = [] if chd_idx is not None else None
    for m in mach_axis:  # row-major: Mach-major, delta varies fastest
        for d in delta_axis:
            cn_v, cm_v, cl_v, ch_v = points[(m, d)]
            cnd_flat.append(cn_v)
            cmd_flat.append(cm_v)
            if cld_idx is not None:
                if cl_v is None:
                    raise ValueError(
                        f"{csv_path}: Cl_d column present in header but "
                        f"some (mach, delta) cells lack a value — "
                        f"partial coverage rejected (Rule #13)"
                    )
                cl_d_flat.append(cl_v)  # type: ignore[union-attr]
            if chd_idx is not None:
                if ch_v is None:
                    raise ValueError(
                        f"{csv_path}: CH_d column present in header but "
                        f"some (mach, delta) cells lack a value — "
                        f"partial coverage rejected (Rule #13)"
                    )
                ch_d_flat.append(ch_v)  # type: ignore[union-attr]
    return _FinDeflGrid(
        mach_axis,
        delta_axis,
        cnd_flat,
        cmd_flat,
        cl_d=cl_d_flat,
        ch_d=ch_d_flat,
    )


def _fin_slopes_per_rad(grid: _FinDeflGrid) -> Tuple[float, float]:
    """Return ``(cn_delta_per_rad, cm_delta_per_rad)`` — the representative
    linear slopes used to MATCH the FinAllocator inverse-mixer to this
    airframe.

    The coefficients scale ~linearly with deflection (Cmd(δ) ≈ slope·δ), so a
    least-squares fit through the origin over every tabulated (δ, C) point
    gives the effective per-radian slope: ``slope = Σ(δ·C) / Σ(δ²)`` with δ in
    radians. The returned signs are preserved exactly: a typical tail table
    has negative cm while a typical canard table has positive cm. Returns
    ``(0.0, 0.0)`` if every δ is zero (degenerate table) — the caller treats a
    zero slope as "no usable fin effectiveness".
    """
    sum_dd = 0.0
    sum_dcn = 0.0
    sum_dcm = 0.0
    n_delta = len(grid.delta_axis_deg)
    for i, _m in enumerate(grid.mach_axis):
        for k, d_deg in enumerate(grid.delta_axis_deg):
            d_rad = math.radians(d_deg)
            idx = i * n_delta + k
            sum_dd += d_rad * d_rad
            sum_dcn += d_rad * grid.cnd[idx]
            sum_dcm += d_rad * grid.cmd[idx]
    if sum_dd <= 0.0:
        return 0.0, 0.0
    return sum_dcn / sum_dd, sum_dcm / sum_dd


def _fin_roll_hinge_slopes_per_rad(
    grid: _FinDeflGrid,
) -> Tuple[Optional[float], Optional[float]]:
    """J-CATALOG-WIRE.2.FIN-CL-CH (2026-06-08) — Cl_d + CH_d per-radian
    slopes (mirror of :func:`_fin_slopes_per_rad`). Returns ``(None, None)``
    when the grid was parsed without Cl_d / CH_d columns (Rule #20
    bit-exact for the 19+ canonical-4-col rockets); returns
    ``(0.0, 0.0)`` if both flats are present but all δ are zero
    (degenerate table); returns the per-radian slopes otherwise.

    The slopes feed:
      * Cl_d slope — BTT autopilot roll-authority sizing (pitch-deflection
        induced rolling moment, body-axis).
      * CH_d slope — servo torque envelope (peak hinge moment per fin per
        radian, body-axis).
    Both are consumed by C++ interpolators and echoed through
    ``AeroSourceReport`` for sizing/provenance.
    """
    if grid.cl_d is None and grid.ch_d is None:
        return None, None
    sum_dd = 0.0
    sum_dcl = 0.0
    sum_dch = 0.0
    n_delta = len(grid.delta_axis_deg)
    for i, _m in enumerate(grid.mach_axis):
        for k, d_deg in enumerate(grid.delta_axis_deg):
            d_rad = math.radians(d_deg)
            idx = i * n_delta + k
            sum_dd += d_rad * d_rad
            if grid.cl_d is not None:
                sum_dcl += d_rad * grid.cl_d[idx]
            if grid.ch_d is not None:
                sum_dch += d_rad * grid.ch_d[idx]
    cl_slope: Optional[float] = (
        (sum_dcl / sum_dd)
        if (grid.cl_d is not None and sum_dd > 0.0)
        else (0.0 if grid.cl_d is not None else None)
    )
    ch_slope: Optional[float] = (
        (sum_dch / sum_dd)
        if (grid.ch_d is not None and sum_dd > 0.0)
        else (0.0 if grid.ch_d is not None else None)
    )
    return cl_slope, ch_slope


@dataclass(frozen=True)
class _FinResolveResult:
    """J-CATALOG-WIRE.2.FIN-CL-CH (2026-06-08) — extended fin-resolve result.

    Pre-Phase-2 the resolver returned a 4-tuple
    ``(cn_interp, cm_interp, cn_slope, cm_slope)``; the dataclass keeps the
    same 4 fields PLUS the new Cl_d / CH_d interpolators and slopes captured from the
    schema-tolerant parser when the catalog CSV is 7-col (rocket_tail_
    single_Gehad1 today). The C++ AerodynamicsModel wire that would
    C++ ``AerodynamicsModel`` consumes these interpolators directly:
    ``cll_delta_2d`` contributes pitch-channel roll cross-coupling, while
    ``ch_delta_2d`` reports the per-fin hinge load without adding it to the
    airframe body moment. The slopes also flow through ``AeroSourceReport``
    for allocator sizing and audit.

    All fields are ``None`` when the resolver fell back (no manifest,
    no fin CSV, malformed CSV, degenerate grid) — Rule #20 bit-exact
    with pre-J-R7.48 inert-fin behaviour. The legacy 4-tuple is exposed
    via :meth:`as_legacy_tuple` so existing callers stay byte-for-byte
    unchanged.
    """

    cn_interp: Optional[Any] = None
    cm_interp: Optional[Any] = None
    cl_interp: Optional[Any] = None
    ch_interp: Optional[Any] = None
    cn_slope: Optional[float] = None
    cm_slope: Optional[float] = None
    cl_slope: Optional[float] = None  # per-radian — None when CSV omits Cl_d
    ch_slope: Optional[float] = None  # per-radian — None when CSV omits CH_d
    cl_d_grid_present: bool = False
    ch_d_grid_present: bool = False

    def as_legacy_tuple(
        self,
    ) -> Tuple[Optional[Any], Optional[Any], Optional[float], Optional[float]]:
        """Backwards-compat: return the pre-J-CATALOG-WIRE.2 4-tuple
        signature for any existing caller that unpacks
        ``cn_d, cm_d, cn_slope, cm_slope``."""
        return self.cn_interp, self.cm_interp, self.cn_slope, self.cm_slope


def _resolve_fin_interpolators(
    catalog_yaml_path: Optional[Path],
) -> Tuple[Optional[Any], Optional[Any], Optional[float], Optional[float]]:
    """Resolve + load the rocket's fin-deflection table from its manifest.

    Returns ``(cn_delta_interp, cm_delta_interp, cn_slope, cm_slope)`` for
    backwards compatibility. The Cl_d / CH_d slopes from 7-col rockets
    flow through :func:`_resolve_fin_interpolators_extended` so the
    existing ``_make_aero`` 4-tuple unpacking stays byte-for-byte unchanged
    (Rule #20).
    """
    return _resolve_fin_interpolators_extended(catalog_yaml_path).as_legacy_tuple()


def _resolve_fin_interpolators_extended(
    catalog_yaml_path: Optional[Path],
    override: Optional[_AeroCsvTextOverride] = None,
) -> _FinResolveResult:
    """J-CATALOG-WIRE.2.FIN-CL-CH (2026-06-08) — extended resolver that
    captures Cl_d / CH_d slopes when the catalog ships a 7-col CSV.

    Returns an empty ``_FinResolveResult`` (all fields ``None``) when no
    usable table is found — so the caller keeps the inert-fin path
    bit-exact. Never raises: a bad table degrades to "no fins", which is
    exactly the pre-J-R7.48 behaviour.

    **Two-source strategy** (Rule #20 preservation + Cl_d/CH_d capture):
      * **Primary**: load the CSV pointed at by ``aero.fin_deflection_csv``
        (often an adapter output ``fin_deflection_coeffs_2d.csv`` that has
        been alpha-mean-collapsed AND stripped of Cl_d/CH_d). This is
        what feeds the Cn / Cm interpolators consumed by AerodynamicsModel.
      * **Secondary**: when a sibling raw ``fin_deflection_coeffs.csv``
        exists in the catalog folder AND it has Cl_d / CH_d columns,
        load it as a SEPARATE secondary call and harvest both the full
        Cl_d / CH_d grids and their per-radian slopes. The full grids feed
        the C++ runtime; the slopes feed allocator sizing and provenance.
    """
    if override is not None:
        csv_path = _materialize_aero_csv_override("fin_deflection", override)
        grid = _load_fin_deflection_coeffs_csv(csv_path)
        cn_slope, cm_slope = _fin_slopes_per_rad(grid)
        if cn_slope == 0.0 and cm_slope == 0.0:
            raise ValueError(
                f"{override.filename}: fin_deflection override has zero "
                "CN/CM slope; at least one fin-effectiveness column must "
                "produce non-zero authority."
            )
        cn_interp = m13_py.aerodynamics.BoundedGridInterpolator(
            [list(grid.mach_axis), list(grid.delta_axis_deg)], list(grid.cnd)
        )
        cm_interp = m13_py.aerodynamics.BoundedGridInterpolator(
            [list(grid.mach_axis), list(grid.delta_axis_deg)], list(grid.cmd)
        )
        cl_slope, ch_slope = _fin_roll_hinge_slopes_per_rad(grid)
        axes = [list(grid.mach_axis), list(grid.delta_axis_deg)]
        return _FinResolveResult(
            cn_interp=cn_interp,
            cm_interp=cm_interp,
            cl_interp=(
                m13_py.aerodynamics.BoundedGridInterpolator(axes, list(grid.cl_d))
                if grid.cl_d is not None
                else None
            ),
            ch_interp=(
                m13_py.aerodynamics.BoundedGridInterpolator(axes, list(grid.ch_d))
                if grid.ch_d is not None
                else None
            ),
            cn_slope=cn_slope,
            cm_slope=cm_slope,
            cl_slope=cl_slope,
            ch_slope=ch_slope,
            cl_d_grid_present=grid.has_cl_d(),
            ch_d_grid_present=grid.has_ch_d(),
        )

    if catalog_yaml_path is None:
        return _FinResolveResult()
    aero_block = _read_aero_block(catalog_yaml_path)
    if not aero_block or "fin_deflection_csv" not in aero_block:
        return _FinResolveResult()
    csv_abs = (catalog_yaml_path.parent / aero_block["fin_deflection_csv"]).resolve()
    try:
        grid = _load_fin_deflection_coeffs_csv(csv_abs)
    except (FileNotFoundError, ValueError):
        return _FinResolveResult()
    cn_slope, cm_slope = _fin_slopes_per_rad(grid)
    if cn_slope == 0.0 and cm_slope == 0.0:
        return _FinResolveResult()
    cn_interp = m13_py.aerodynamics.BoundedGridInterpolator(
        [list(grid.mach_axis), list(grid.delta_axis_deg)], list(grid.cnd)
    )
    cm_interp = m13_py.aerodynamics.BoundedGridInterpolator(
        [list(grid.mach_axis), list(grid.delta_axis_deg)], list(grid.cmd)
    )
    # Primary source may already carry Cl_d / CH_d (the 7-col CSV path —
    # any future rocket whose yaml points directly at the raw 7-col file).
    cl_slope, ch_slope = _fin_roll_hinge_slopes_per_rad(grid)
    axes = [list(grid.mach_axis), list(grid.delta_axis_deg)]
    cl_interp = (
        m13_py.aerodynamics.BoundedGridInterpolator(axes, list(grid.cl_d))
        if grid.cl_d is not None
        else None
    )
    ch_interp = (
        m13_py.aerodynamics.BoundedGridInterpolator(axes, list(grid.ch_d))
        if grid.ch_d is not None
        else None
    )
    cl_d_present = grid.has_cl_d()
    ch_d_present = grid.has_ch_d()

    # Secondary: when the primary was an adapter output (the conventional
    # ``fin_deflection_coeffs_2d.csv``) and the raw 7-col
    # ``fin_deflection_coeffs.csv`` sits alongside in the catalog folder,
    # extract the Cl_d / CH_d slopes from the raw source for the report.
    # Failures here are silent (Rule #20 bit-exact — the slopes simply
    # stay None).
    if cl_d_present is False and ch_d_present is False:
        sibling = catalog_yaml_path.parent / "fin_deflection_coeffs.csv"
        if sibling.is_file() and sibling.resolve() != csv_abs:
            try:
                raw_grid = _load_fin_deflection_coeffs_csv(sibling)
                if raw_grid.has_cl_d() or raw_grid.has_ch_d():
                    raw_cl_slope, raw_ch_slope = _fin_roll_hinge_slopes_per_rad(raw_grid)
                    cl_slope = raw_cl_slope
                    ch_slope = raw_ch_slope
                    cl_d_present = raw_grid.has_cl_d()
                    ch_d_present = raw_grid.has_ch_d()
                    raw_axes = [
                        list(raw_grid.mach_axis),
                        list(raw_grid.delta_axis_deg),
                    ]
                    if raw_grid.cl_d is not None:
                        cl_interp = m13_py.aerodynamics.BoundedGridInterpolator(
                            raw_axes, list(raw_grid.cl_d)
                        )
                    if raw_grid.ch_d is not None:
                        ch_interp = m13_py.aerodynamics.BoundedGridInterpolator(
                            raw_axes, list(raw_grid.ch_d)
                        )
            except (FileNotFoundError, ValueError):
                pass  # Rule #20 bit-exact — slopes stay None

    return _FinResolveResult(
        cn_interp=cn_interp,
        cm_interp=cm_interp,
        cl_interp=cl_interp,
        ch_interp=ch_interp,
        cn_slope=cn_slope,
        cm_slope=cm_slope,
        cl_slope=cl_slope,
        ch_slope=ch_slope,
        cl_d_grid_present=cl_d_present,
        ch_d_grid_present=ch_d_present,
    )


# ---------------------------------------------------------------------------
# Fin-deflection drag (CAD) runtime wire.
#
# The C++ fleet factory has always consumed this optional table, but the
# production Python `/api/runs` factory used to hard-disable fin drag. Reuse
# the native fleet loader here so schema aliases, physical envelopes, dense-
# grid validation and row-major layout have one implementation (Rule #23).
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _FinDragResolveResult:
    cd_interp: Optional[Any] = None
    source: str = "default_none"  # "catalog" | "default_none"
    csv_path: Optional[str] = None
    grid_mach_count: int = 0
    grid_delta_count: int = 0


def _resolve_fin_drag_interpolator(
    catalog_yaml_path: Optional[Path],
) -> _FinDragResolveResult:
    """Resolve ``fin_deflection_drag.csv`` exactly like the C++ factory.

    An absent optional file preserves the historical no-fin-drag path. An
    explicitly declared missing or malformed file fails loud: silently
    replacing authored CAD with zero drag would make a guided run look valid
    while changing its axial acceleration and range.
    """
    if catalog_yaml_path is None:
        return _FinDragResolveResult()
    aero_block = _read_aero_block(catalog_yaml_path)
    if not aero_block:
        return _FinDragResolveResult()

    explicit = "fin_deflection_drag_csv" in aero_block
    csv_rel = aero_block.get("fin_deflection_drag_csv", "fin_deflection_drag.csv")
    csv_abs = (catalog_yaml_path.parent / str(csv_rel)).resolve()
    if not csv_abs.is_file():
        if explicit:
            raise FileNotFoundError(f"declared fin-deflection drag CSV not found: {csv_abs}")
        return _FinDragResolveResult()

    table = m13_py.fleet.load_fin_deflection_drag(str(csv_abs))
    mach_axis = list(table.mach_axis)
    delta_axis = list(table.delta_axis_deg)
    cd_delta = list(table.cd_delta)
    return _FinDragResolveResult(
        cd_interp=m13_py.aerodynamics.BoundedGridInterpolator([mach_axis, delta_axis], cd_delta),
        source="catalog",
        csv_path=str(csv_abs),
        grid_mach_count=len(mach_axis),
        grid_delta_count=len(delta_axis),
    )


# ---------------------------------------------------------------------------
# J-CATALOG-WIRE.1.DAMPING (2026-06-08) — Resolve + build the 5 damping
# interpolators (Cmq, Cnq, Clp, +optional Clnr, Cyr) for an AerodynamicsModel.
# Same fail-loud-and-fall-back pattern as _resolve_fin_interpolators.
# Returns 5 Nones when no usable table is found ⇒ Rule #20 bit-exact path
# (the C++ ctor falls back to CMq_default / Cnq_default / Clp_default scalars).
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _DampingResolveResult:
    """Resolved damping interpolators + provenance for the AeroSourceReport."""

    cmq: Optional[Any]
    cnq: Optional[Any]
    clp: Optional[Any]
    clnr: Optional[Any]
    cyr: Optional[Any]
    source: str  # "catalog" | "default_scalars" | "not_found"
    csv_path: Optional[str]
    grid_mach_count: int
    grid_alpha_count: int
    extended: bool  # True ⇒ Clnr + Cyr also wired (7-col CSV)


def _resolve_damping_interpolators(
    catalog_yaml_path: Optional[Path],
    override: Optional[_AeroCsvTextOverride] = None,
) -> _DampingResolveResult:
    """Resolve + load the rocket's damping table from its manifest.

    Returns a ``_DampingResolveResult`` with all 5 interpolators ``None``
    and ``source == "default_scalars"`` when no usable table is found —
    so the caller keeps the C++ scalar-default path bit-exact (Rule #20).
    Never raises: a bad table degrades to "default scalars", which is
    exactly the pre-J-CATALOG-WIRE.1.DAMPING behaviour.
    """
    not_found = _DampingResolveResult(
        cmq=None,
        cnq=None,
        clp=None,
        clnr=None,
        cyr=None,
        source="default_scalars",
        csv_path=None,
        grid_mach_count=0,
        grid_alpha_count=0,
        extended=False,
    )
    if override is not None:
        csv_path = _materialize_aero_csv_override("damping_coeffs", override)
        grid = _load_damping_coeffs_csv(csv_path)

        axes = [list(grid.mach_axis), list(grid.alpha_axis)]
        cmq_interp = m13_py.aerodynamics.BoundedGridInterpolator(axes, list(grid.cmq))
        cnq_interp = m13_py.aerodynamics.BoundedGridInterpolator(axes, list(grid.cnq))
        clp_interp = m13_py.aerodynamics.BoundedGridInterpolator(axes, list(grid.clp))
        clnr_interp: Optional[Any] = None
        cyr_interp: Optional[Any] = None
        if grid.has_extended():
            clnr_interp = m13_py.aerodynamics.BoundedGridInterpolator(
                axes,
                list(grid.clnr),  # type: ignore[arg-type]
            )
            cyr_interp = m13_py.aerodynamics.BoundedGridInterpolator(
                axes,
                list(grid.cyr),  # type: ignore[arg-type]
            )

        return _DampingResolveResult(
            cmq=cmq_interp,
            cnq=cnq_interp,
            clp=clp_interp,
            clnr=clnr_interp,
            cyr=cyr_interp,
            source="override",
            csv_path=override.filename,
            grid_mach_count=len(grid.mach_axis),
            grid_alpha_count=len(grid.alpha_axis),
            extended=grid.has_extended(),
        )
    if catalog_yaml_path is None:
        return not_found
    aero_block = _read_aero_block(catalog_yaml_path)
    if not aero_block or "damping_coeffs_csv" not in aero_block:
        return not_found
    csv_abs = (catalog_yaml_path.parent / aero_block["damping_coeffs_csv"]).resolve()
    try:
        grid = _load_damping_coeffs_csv(csv_abs)
    except (FileNotFoundError, ValueError):
        return not_found

    axes = [list(grid.mach_axis), list(grid.alpha_axis)]
    cmq_interp = m13_py.aerodynamics.BoundedGridInterpolator(axes, list(grid.cmq))
    cnq_interp = m13_py.aerodynamics.BoundedGridInterpolator(axes, list(grid.cnq))
    clp_interp = m13_py.aerodynamics.BoundedGridInterpolator(axes, list(grid.clp))
    clnr_interp: Optional[Any] = None
    cyr_interp: Optional[Any] = None
    if grid.has_extended():
        clnr_interp = m13_py.aerodynamics.BoundedGridInterpolator(
            axes,
            list(grid.clnr),  # type: ignore[arg-type]
        )
        cyr_interp = m13_py.aerodynamics.BoundedGridInterpolator(
            axes,
            list(grid.cyr),  # type: ignore[arg-type]
        )

    return _DampingResolveResult(
        cmq=cmq_interp,
        cnq=cnq_interp,
        clp=clp_interp,
        clnr=clnr_interp,
        cyr=cyr_interp,
        source="catalog",
        csv_path=str(csv_abs),
        grid_mach_count=len(grid.mach_axis),
        grid_alpha_count=len(grid.alpha_axis),
        extended=grid.has_extended(),
    )


@dataclass(frozen=True)
class AeroSourceReport:
    """Telemetry: which aero path the simulator actually consumed.

    Surfaced into ``RunResponse.aero`` so the wizard never has to guess
    whether its CSV upload / CA-multiplier was honoured. ``source`` is
    one of ``"override" | "catalog_csv" | "synthetic"``.

    Frame-material was explicitly removed from the system on 2026-05-12
    (vaporware cleanup — no consumer actually read it). The CA knob is
    therefore a single user-level multiplier sourced from the Page 1.7
    advanced field.
    """

    source: str  # "override" | "catalog_csv" | "synthetic"
    grid_mach_count: int  # number of unique Mach points in the consumed grid
    grid_alpha_count: int  # number of unique alpha points
    csv_path: Optional[str] = None  # populated for "catalog_csv"
    override_filename: Optional[str] = None  # populated for "override"
    user_ca_multiplier: float = 1.0
    # J-R7.48 — fin control effectiveness. ``fin_control_live`` is True when
    # the ``fin_deflection_coeffs.csv`` was loaded into the AerodynamicsModel
    # (CN_delta / CM_delta interpolators), so fin deflections produce real
    # control moments instead of being silently inert. The two per-radian
    # slopes are the representative linear fits (Σδ·C / Σδ²) used to MATCH the
    # FinAllocator inverse-mixer to this airframe (Rule #23 — single source so
    # the allocator sign + scale agree with the plant; a mismatch diverges or
    # saturates). None ⇒ no fin table (synthetic / 3-D / missing CSV) ⇒ the
    # caller keeps the default FinAllocator params and the run is bit-exact
    # with the pre-J-R7.48 inert-fin path.
    fin_control_live: bool = False
    fin_cn_delta_per_rad: Optional[float] = None  # source normal-force Cnd slope
    fin_cm_delta_per_rad: Optional[float] = None  # body-pitch/source Cmd slope
    # Canonical body-yaw moment derivative: body +Z = source -Y, hence -Cmd.
    fin_yaw_moment_delta_per_rad: Optional[float] = None
    # Reference area + length the moment coefficients are normalised to —
    # the FinAllocator inverse-mixer needs the SAME (s_ref, d_ref) the aero
    # uses or the loop gain is mis-scaled. Echoed here so the chain builder
    # has a single source for all four matching numbers.
    s_ref_m2: Optional[float] = None
    d_ref_m: Optional[float] = None
    # J-CATALOG-WIRE.1.DAMPING (2026-06-08) — damping table provenance.
    # ``damping_source`` is one of "catalog" | "default_scalars". When
    # "catalog" the C++ AerodynamicsModel reads from the real (Mach,
    # alpha) grid; when "default_scalars" the C++ ctor falls back to
    # scalar `CMq_default`/`Cnq_default`/`Clp_default` defaults (Rule
    # #20 bit-exact with pre-J-CATALOG-WIRE.1.DAMPING). The 7-col
    # extended table is signalled by ``damping_extended=True``.
    damping_source: str = "default_scalars"  # "catalog" | "default_scalars"
    damping_csv_path: Optional[str] = None
    damping_extended: bool = False
    # J-CATALOG-WIRE.2.FIN-CL-CH (2026-06-08) — Cl_d / CH_d slopes captured
    # from 7-col fin_deflection_coeffs.csv (expanded tail-fin tables +
    # any future BTT airframe). Both ``None`` when the source CSV is
    # 4-col / 5-col canonical (Rule #20 bit-exact for the 19+ rockets
    # that pre-date J-CATALOG-WIRE.2). The C++ AerodynamicsModel consumes
    # the matching 2-D grids as cll_delta_2d / ch_delta_2d; hinge load is
    # diagnostic/actuator truth and is never folded into the body moment.
    fin_cl_delta_per_rad: Optional[float] = None
    fin_ch_delta_per_rad: Optional[float] = None
    fin_cl_d_grid_present: bool = False
    fin_ch_d_grid_present: bool = False
    # Legacy CAD table: per-fin axial drag caused by control deflection.
    # "catalog" proves the Python `/api/runs` factory loaded and forwarded
    # the table; "default_none" preserves rockets that do not author one.
    fin_drag_source: str = "default_none"  # "catalog" | "default_none"
    fin_drag_csv_path: Optional[str] = None
    fin_drag_mach_count: int = 0
    fin_drag_delta_count: int = 0
    # J-CATALOG-WIRE.3.ROLL-AERO (2026-06-08) — telemetry of the 3-D
    # cll_roll(Mach, alpha, def_roll) interpolator. ``roll_aero_source``
    # is ``"catalog"`` when the rocket's ``roll_aero_coeffs.csv`` is
    # successfully parsed + threaded into AerodynamicsConfig.cll_roll,
    # otherwise ``"default_none"`` (C++ ctor falls back to std::nullopt
    # ⇒ no roll moment from roll-fin deflection — bit-exact pre-wire).
    # ``roll_aero_csv_path`` is the absolute resolved path when loaded,
    # ``None`` when the source is "default_none". The grid-shape fields
    # let consumers tell "wired catalog" from "fallback" without re-
    # parsing the YAML / CSV themselves.
    roll_aero_source: str = "default_none"  # "catalog" | "default_none"
    roll_aero_csv_path: Optional[str] = None
    roll_aero_mach_count: int = 0
    roll_aero_alpha_count: int = 0
    roll_aero_def_roll_count: int = 0
    # J-ROLL-ALLOC-WIRE (2026-07-03) — signed DIRECT roll-control
    # effectiveness slope ∂Cll/∂def_roll [1/rad] extracted from the same
    # roll_aero table. Fed to the FinAllocator's ``cl_delta`` so the
    # inverse-mixer inverts roll with the airframe's real sign + scale
    # (was hard-defaulted to +1.0 ⇒ sign-inverted roll departure).
    # ``None`` ⇒ no usable roll authority ⇒ allocator keeps its inert
    # default (Rule #20 bit-exact for roll-less airframes).
    fin_roll_ctrl_slope_per_rad: Optional[float] = None
    # J-CATALOG-WIRE.4.CA-3D (2026-06-08) — Reynolds-aware CA pair
    # telemetry. ``ca_3d_source`` is:
    #   * ``"catalog_pair"`` — BOTH motor_on + motor_off tables loaded
    #     and share axes; C++ runs mode B (table switch on motor_on
    #     flag, CA_motor_multiplier suppressed)
    #   * ``"catalog_motor_on_only"`` — only motor_on table loaded
    #     (catalog has motor_on CSV but motor_off is absent/malformed/
    #     axis-mismatched); C++ runs mode A (single 3-D table +
    #     CA_motor_multiplier active for plume effect)
    #   * ``"default_2d"`` — neither table loaded; legacy 2-D CA from
    #     aero_coeffs.csv (or synthetic) is the source of truth (Rule
    #     #20 bit-exact pre-J-CATALOG-WIRE.4)
    ca_3d_source: str = "default_2d"
    ca_3d_motor_on_csv_path: Optional[str] = None
    ca_3d_motor_off_csv_path: Optional[str] = None
    ca_3d_mach_count: int = 0
    ca_3d_alpha_count: int = 0
    ca_3d_reynolds_count: int = 0
    # Optional launcher-support CAA is still owned and interpolated by the
    # AerodynamicsModel.  These fields make presence/absence visible without
    # turning the table into an operator launcher parameter.
    launcher_support_caa_source: str = "default_none"
    launcher_support_caa_csv_path: Optional[str] = None
    launcher_support_caa_mach_count: int = 0
    launcher_support_caa_reynolds_count: int = 0


@dataclass(frozen=True)
class PropulsionSourceReport:
    """J-R3.7.4 — Telemetry: which propulsion path the simulator consumed.

    ``kind`` is ``"solid"`` (legacy CSV thrust curve) or ``"liquid"`` /
    ``"hybrid"`` (real engine pre-bake). Surfaced into
    ``RunResponse.propulsion`` only when ``kind != "solid"`` so the
    wizard can hide the panel on every legacy run.

    All burn-summary fields are populated regardless of kind, but the
    response model only exposes them for liquid/hybrid since the solid
    path already echoes its summary via ``RunResponse.history`` thrust
    samples.

    @req SR-PROP-WIRE-001 SR-PROP-WIRE-002
    """

    kind: str  # "solid" | "liquid" | "hybrid"
    burn_time_s: float
    total_impulse_Ns: float
    avg_thrust_sl_N: float
    avg_isp_s: float
    nozzle_exit_area_m2: float
    propellant_initial_kg: float
    propellant_consumed_kg: float
    reached_steady_state: bool = True
    burned_to_grain_outer: bool = False
    # J-R3.7.4-THROTTLE — populated only for liquid burns driven by a
    # profile (vs. the legacy scalar `throttle_command`). Surfaced into
    # the UI's Stage-4 panel so the operator can verify the engine
    # actually saw the commanded waveform (vs. min_throttle cutoffs).
    used_throttle_profile: bool = False
    profile_waypoints: int = 0
    min_throttle_commanded: float = 0.0
    max_throttle_commanded: float = 0.0
    cutoff_below_min_throttle_count: int = 0


def _make_aero(
    preset: RocketPreset,
    *,
    catalog_yaml_path: Optional[Path] = None,
    override_grid: Optional[
        Tuple[List[float], List[float], List[List[float]], List[List[float]], List[List[float]]]
    ] = None,
    override_filename: Optional[str] = None,
    aero_table_overrides: Optional[Mapping[str, _AeroCsvTextOverride]] = None,
    user_ca_multiplier: float = 1.0,
    sideslip_angle_policy_override: Optional[str] = None,
    ca_angle_policy_override: Optional[str] = None,
    user_cn_multiplier: float = 1.0,  # J-MC.15-PHASE16-K
    user_cm_multiplier: float = 1.0,  # J-MC.15-PHASE16-K
    # J-MC.AERO.TIER2.WIRE (2026-06-07) — Phase 16 K Tier-2 (10 new MC
    # dispersion dimensions). Each multiplier defaults to 1.0 (or 0.0 for
    # the additive CP_shift_m offset) so every pre-J-MC.AERO.TIER2.WIRE
    # caller stays bit-exact (Rule #20). Forwarded to whichever of the 3
    # aero builder paths wins (override / catalog CSV / synthetic). The
    # Magnus_multiplier is captured-but-inert in the aero compute path;
    # SpinStabilizationModel reads it via J-MC.AERO.TIER2.MAGNUS-WIRE.
    # Envelope validation mirrors the Pydantic [0.1, 10.0] bounds on
    # RunRequest.{cy,clp,cnr,cn_delta,cm_delta,base_drag,compressibility,
    # fin_effectiveness,magnus}_multiplier and the [-0.5, 0.5] bounds on
    # cp_shift_m (PHYSICAL_ENVELOPE::vehicle-aero-cp-shift).
    user_cy_multiplier: float = 1.0,
    user_clp_multiplier: float = 1.0,
    user_cnr_multiplier: float = 1.0,
    user_cn_delta_multiplier: float = 1.0,
    user_cm_delta_multiplier: float = 1.0,
    user_cp_shift_m: float = 0.0,
    user_magnus_multiplier: float = 1.0,
    user_base_drag_multiplier: float = 1.0,
    user_compressibility_multiplier: float = 1.0,
    user_fin_effectiveness_multiplier: float = 1.0,
    apply_high_mach_correction: bool = False,
    high_mach_cone_half_angle_deg: float = 12.0,
    fin_location: Optional[str] = None,
    n_fins: int = 4,
    fin_config: Optional[str] = None,
    wing: Optional[Any] = None,
) -> Tuple["m13_py.aerodynamics.AerodynamicsModel", AeroSourceReport]:
    """Choose the aero path with strict priority:

    1. ``override_grid`` — wizard CSV upload (Tier 1).
    2. ``catalog_yaml_path`` ``aero.aero_coeffs_csv`` — real catalog CSV
       (Tier 2). Includes both legacy 6DOF rockets (CFD-derived) and
       fleet rockets (synthesised via ``tools/migrate_fleet_to_rockets``).
    3. ``_synthetic_aero(preset)`` — analytical fall-back (legacy).

    The ``user_ca_multiplier`` knob compounds onto whichever path wins,
    applied via the ``CA_multiplier`` constructor arg of
    ``AerodynamicsModel``. Defaults to ``1.0`` (bit-exact to the legacy
    path). Validated (NOT silently clamped) to ``[0.1, 10.0]`` to mirror
    the Pydantic bounds on ``RunRequest.ca_multiplier`` and the C++
    ``physical_envelope::assert_vehicle_aero_ca_multiplier`` envelope.

    J-R7.34.PAGE17-ENVELOPE-FOLLOWUP (2026-06-03) Rule #13 + Rule #15:
    pre-fix the line below was a silent clamp ``max(0.1, min(user, 10.0))``
    that coerced out-of-band values without telling the caller — a Rule
    #15 band-aid that hid the Rule #32 envelope. Now any direct caller
    bypassing the Pydantic boundary (test fixture, pybind notebook,
    fleet script, replay runner) gets a ``ValueError`` with the
    structured detail naming the envelope.

    Returns ``(model, report)`` so the caller can echo the actual
    consumption back via ``RunResponse.aero``.

    @req SR-AER-OVR-001 SR-AER-CAM-001
    """
    if sideslip_angle_policy_override is not None:
        # Validate at this boundary even for direct Python callers that bypass
        # the Pydantic wire, then replace only the typed model contract.
        _sideslip_angle_policy_enum(sideslip_angle_policy_override)
        preset = dataclasses.replace(
            preset,
            sideslip_angle_policy=sideslip_angle_policy_override,
        )
    if ca_angle_policy_override is not None:
        _ca_angle_policy_enum(ca_angle_policy_override)
        preset = dataclasses.replace(
            preset,
            ca_angle_policy=ca_angle_policy_override,
        )

    user_mult_raw = float(user_ca_multiplier)
    if not (0.1 <= user_mult_raw <= 10.0):
        raise ValueError(
            f"_make_aero: user_ca_multiplier={user_mult_raw} out of "
            f"envelope [0.1, 10.0] (PHYSICAL_ENVELOPE::"
            f"vehicle-aero-ca-multiplier). "
            f"Author Page 1.7 CA_multiplier within bounds or omit the "
            f"override entirely to use the catalog default (1.0)."
        )
    user_mult = user_mult_raw
    # J-MC.15-PHASE16-K — validate CN + CM multipliers same envelope.
    user_cn_mult_raw = float(user_cn_multiplier)
    if not (0.1 <= user_cn_mult_raw <= 10.0):
        raise ValueError(
            f"_make_aero: user_cn_multiplier={user_cn_mult_raw} out of "
            f"envelope [0.1, 10.0]. Default 1.0 ⇒ no scaling."
        )
    user_cm_mult_raw = float(user_cm_multiplier)
    if not (0.1 <= user_cm_mult_raw <= 10.0):
        raise ValueError(
            f"_make_aero: user_cm_multiplier={user_cm_mult_raw} out of "
            f"envelope [0.1, 10.0]. Default 1.0 ⇒ no scaling."
        )
    user_cn_mult = user_cn_mult_raw
    user_cm_mult = user_cm_mult_raw

    # J-MC.AERO.TIER2.WIRE (2026-06-07) — Phase 16 K Tier-2 envelope
    # validation. 9 multiplier knobs share the [0.1, 10.0] envelope
    # (matches Pydantic RunRequest bounds + CY/Clp/Cnr/CN_δ/CM_δ/Magnus/
    # base_drag/compressibility/fin_effectiveness multiplier bounds). The
    # CP_shift_m offset uses a tighter [-0.5, 0.5] m envelope (matches
    # PHYSICAL_ENVELOPE::vehicle-aero-cp-shift). Any direct caller
    # bypassing the Pydantic boundary (test fixture, pybind notebook,
    # fleet script, replay runner) gets a ValueError with the structured
    # detail naming the offending knob (Rule #13 fail-loud, Rule #15
    # root cause: a silent clamp at this layer would hide an out-of-band
    # operator input or a buggy MC dispersion sampler).
    def _validate_mult(name: str, raw: float, lo: float = 0.1, hi: float = 10.0) -> float:
        v = float(raw)
        if not (lo <= v <= hi):
            raise ValueError(
                f"_make_aero: {name}={v} out of envelope [{lo}, {hi}]. "
                f"Default 1.0 ⇒ no scaling (Rule #32 PHYSICAL_ENVELOPE)."
            )
        return v

    user_cy_mult = _validate_mult("user_cy_multiplier", user_cy_multiplier)
    user_clp_mult = _validate_mult("user_clp_multiplier", user_clp_multiplier)
    user_cnr_mult = _validate_mult("user_cnr_multiplier", user_cnr_multiplier)
    user_cn_delta_mult = _validate_mult("user_cn_delta_multiplier", user_cn_delta_multiplier)
    user_cm_delta_mult = _validate_mult("user_cm_delta_multiplier", user_cm_delta_multiplier)
    user_magnus_mult = _validate_mult("user_magnus_multiplier", user_magnus_multiplier)
    user_base_drag_mult = _validate_mult("user_base_drag_multiplier", user_base_drag_multiplier)
    user_compressibility_mult = _validate_mult(
        "user_compressibility_multiplier", user_compressibility_multiplier
    )
    user_fin_eff_mult = _validate_mult(
        "user_fin_effectiveness_multiplier", user_fin_effectiveness_multiplier
    )
    # CP shift is an ADDITIVE offset (metres), not a multiplier — narrower
    # envelope to keep the CP from leaving the airframe.
    user_cp_shift = _validate_mult("user_cp_shift_m", user_cp_shift_m, lo=-0.5, hi=0.5)

    # J-R7.48 — Resolve the fin control-effectiveness table ONCE (independent
    # of which body-aero tier wins below). When present, the CN_delta/CM_delta
    # interpolators make fin deflections produce real control moments, and the
    # per-radian slopes let the caller MATCH the FinAllocator to this airframe.
    # None ⇒ inert-fin path (bit-exact with pre-J-R7.48).
    # J-CATALOG-WIRE.2.FIN-CL-CH (2026-06-08): switched to the extended
    # resolver that also captures Cl_d / CH_d slopes from 7-col rockets.
    table_overrides = aero_table_overrides or {}
    fin_res = _resolve_fin_interpolators_extended(
        catalog_yaml_path,
        table_overrides.get("fin_deflection"),
    )
    cn_d = fin_res.cn_interp
    cm_d = fin_res.cm_interp
    cn_slope = fin_res.cn_slope
    cm_slope = fin_res.cm_slope
    fin_live = cn_d is not None

    # Legacy CAD(Mach, |delta|): axial drag increment from each deflected
    # fin. This is orthogonal to CN/CM effectiveness and therefore applies
    # to all three body-aero tiers (operator override, catalog, synthetic).
    fin_drag = _resolve_fin_drag_interpolator(catalog_yaml_path)

    # J-CATALOG-WIRE.1.DAMPING (2026-06-08) — Resolve the damping table
    # ONCE (independent of which body-aero tier wins below). When present,
    # the 5 interpolators (Cmq, Cnq, Clp, +optional Clnr/Cyr) populate
    # AerodynamicsConfig and the C++ compute path consumes them instead of
    # the scalar `CMq_default`/`Cnq_default`/`Clp_default` fallbacks.
    # `default_scalars` ⇒ Rule #20 bit-exact with pre-J-CATALOG-WIRE.1.DAMPING.
    damping = _resolve_damping_interpolators(
        catalog_yaml_path,
        table_overrides.get("damping_coeffs"),
    )

    # J-CATALOG-WIRE.3.ROLL-AERO (2026-06-08) — Resolve the roll-moment
    # 3-D table (Mach × alpha × def_roll → Cll) ONCE. When present, the
    # interpolator populates AerodynamicsConfig.cll_roll and the C++
    # `aerodynamics.cpp::get_roll_moment_coeff` switches from
    # `Cll_static_default = 0.0` to the real table. ``default_none`` ⇒
    # std::nullopt fallback in the C++ ctor ⇒ pre-J-CATALOG-WIRE.3
    # (no aerodynamic roll moment from roll-fin deflection — Rule #20
    # bit-exact).
    roll_aero = _resolve_roll_aero_interpolator(
        catalog_yaml_path,
        table_overrides.get("roll_aero"),
    )

    # J-CATALOG-WIRE.4.CA-3D (2026-06-08) — Resolve the Reynolds-aware
    # CA pair (Mach × alpha × Reynolds → CA, motor on/off) ONCE.
    # When BOTH motor_on + motor_off are present and share axes, the
    # C++ side runs in mode B (table switch — CA_motor_multiplier is
    # suppressed per aerodynamics.hpp:87-92); when only motor_on is
    # available, mode A (single 3-D table + multiplier active); when
    # neither is loadable, ``source="default_2d"`` keeps the legacy
    # 2-D CA path bit-exact (Rule #20).
    ca_pair = _resolve_ca_3d_pair(
        catalog_yaml_path,
        table_overrides.get("ca_3d_motor_on"),
        table_overrides.get("ca_3d_motor_off"),
    )
    launcher_support_caa = _resolve_launcher_support_caa(
        catalog_yaml_path
    )

    # ---- 1. Wizard override (Tier 1) ---------------------------------------
    if override_grid is not None:
        override_ca_pair = ca_pair if ca_pair.source.startswith("override") else None
        mach_axis, alpha_axis, ca_grid, cn_grid, cm_grid = override_grid
        ca_flat = [v for row in ca_grid for v in row]
        cn_flat = [v for row in cn_grid for v in row]
        cm_flat = [v for row in cm_grid for v in row]
        model = _aero_from_grid(
            preset,
            mach_axis=mach_axis,
            alpha_axis=alpha_axis,
            ca_flat=ca_flat,
            cn_flat=cn_flat,
            cm_flat=cm_flat,
            apply_high_mach_correction=apply_high_mach_correction,
            high_mach_cone_half_angle_deg=high_mach_cone_half_angle_deg,
            ca_multiplier=user_mult,
            cn_multiplier=user_cn_mult,  # J-MC.15-PHASE16-K
            cm_multiplier=user_cm_mult,  # J-MC.15-PHASE16-K
            # J-MC.AERO.TIER2.WIRE (2026-06-07) — Phase 16 K Tier-2 (10
            # new aero MC dispersion dimensions) reach the override path.
            cy_multiplier=user_cy_mult,
            clp_multiplier=user_clp_mult,
            cnr_multiplier=user_cnr_mult,
            cn_delta_multiplier=user_cn_delta_mult,
            cm_delta_multiplier=user_cm_delta_mult,
            cp_shift_m=user_cp_shift,
            magnus_multiplier=user_magnus_mult,
            base_drag_multiplier=user_base_drag_mult,
            compressibility_multiplier=user_compressibility_mult,
            fin_effectiveness_multiplier=user_fin_eff_mult,
            fin_location=fin_location,
            n_fins=n_fins,
            fin_config=fin_config,
            cn_delta=cn_d,
            cm_delta=cm_d,
            wing=wing,
            # J-CATALOG-WIRE.1.DAMPING (2026-06-08) — damping interpolators
            # reach the override path too (the wizard's CSV upload still
            # benefits from the catalog-resolved damping; the override
            # replaces only the body Cd/Cn/Cm grid, not the damping table).
            cmq=damping.cmq,
            cnq=damping.cnq,
            clp=damping.clp,
            clnr=damping.clnr,
            cyr=damping.cyr,
            # J-CATALOG-WIRE.3.ROLL-AERO (2026-06-08) — roll-moment 3-D
            # interpolator reaches the override path too. The override
            # replaces only the body grid; the catalog's roll table is
            # orthogonal and still applies to the airframe being
            # overridden. None ⇒ no roll moment (std::nullopt fallback).
            cll_roll=roll_aero.cll_roll,
            cd_delta=fin_drag.cd_interp,
            cll_delta_2d=fin_res.cl_interp,
            ch_delta_2d=fin_res.ch_interp,
            # J-AERO-TABLE-AUTHORING — catalog CA-3D remains suppressed
            # when the primary body grid is operator-authored, but an
            # operator-authored CA-3D override is also intentional and
            # must reach the runtime.
            ca_3d_motor_on=(override_ca_pair.ca_3d if override_ca_pair else None),
            ca_3d_motor_off=(override_ca_pair.ca_motor_off if override_ca_pair else None),
            launcher_support_caa=launcher_support_caa.interpolator,
        )
        return model, AeroSourceReport(
            source="override",
            grid_mach_count=len(mach_axis),
            grid_alpha_count=len(alpha_axis),
            override_filename=override_filename,
            user_ca_multiplier=user_mult,
            fin_control_live=fin_live,
            fin_cn_delta_per_rad=cn_slope,
            fin_cm_delta_per_rad=cm_slope,
            fin_yaw_moment_delta_per_rad=(-cm_slope if cm_slope is not None else None),
            s_ref_m2=preset.S_ref,
            d_ref_m=preset.D_body,
            damping_source=damping.source,
            damping_csv_path=damping.csv_path,
            damping_extended=damping.extended,
            fin_cl_delta_per_rad=fin_res.cl_slope,
            fin_ch_delta_per_rad=fin_res.ch_slope,
            fin_cl_d_grid_present=fin_res.cl_d_grid_present,
            fin_ch_d_grid_present=fin_res.ch_d_grid_present,
            fin_drag_source=fin_drag.source,
            fin_drag_csv_path=fin_drag.csv_path,
            fin_drag_mach_count=fin_drag.grid_mach_count,
            fin_drag_delta_count=fin_drag.grid_delta_count,
            roll_aero_source=roll_aero.source,
            roll_aero_csv_path=roll_aero.csv_path,
            roll_aero_mach_count=roll_aero.grid_mach_count,
            roll_aero_alpha_count=roll_aero.grid_alpha_count,
            roll_aero_def_roll_count=roll_aero.grid_def_roll_count,
            fin_roll_ctrl_slope_per_rad=roll_aero.ctrl_slope_per_rad,
            # J-AERO-TABLE-AUTHORING — catalog CA-3D is not grafted onto
            # a primary override, but operator-authored CA-3D overrides
            # do reach the C++ AerodynamicsModel and are reported here.
            ca_3d_source=(ca_pair.source if override_ca_pair else "default_2d"),
            ca_3d_motor_on_csv_path=(ca_pair.motor_on_csv_path if override_ca_pair else None),
            ca_3d_motor_off_csv_path=(ca_pair.motor_off_csv_path if override_ca_pair else None),
            ca_3d_mach_count=(ca_pair.grid_mach_count if override_ca_pair else 0),
            ca_3d_alpha_count=(ca_pair.grid_alpha_count if override_ca_pair else 0),
            ca_3d_reynolds_count=(ca_pair.grid_reynolds_count if override_ca_pair else 0),
            launcher_support_caa_source=launcher_support_caa.source,
            launcher_support_caa_csv_path=launcher_support_caa.csv_path,
            launcher_support_caa_mach_count=launcher_support_caa.mach_count,
            launcher_support_caa_reynolds_count=(
                launcher_support_caa.reynolds_count
            ),
        )

    # ---- 2. Catalog CSV (Tier 2) -------------------------------------------
    if catalog_yaml_path is not None:
        aero_block = _read_aero_block(catalog_yaml_path)
        if aero_block and "aero_coeffs_csv" in aero_block:
            csv_rel = aero_block["aero_coeffs_csv"]
            csv_abs = (catalog_yaml_path.parent / csv_rel).resolve()
            try:
                grid = _load_aero_coeffs_csv(csv_abs)
                model = _aero_from_grid(
                    preset,
                    mach_axis=grid.mach_axis,
                    alpha_axis=grid.alpha_axis,
                    ca_flat=grid.ca,
                    cn_flat=grid.cn,
                    cm_flat=grid.cm,
                    apply_high_mach_correction=apply_high_mach_correction,
                    high_mach_cone_half_angle_deg=high_mach_cone_half_angle_deg,
                    ca_multiplier=user_mult,
                    cn_multiplier=user_cn_mult,  # J-MC.15-PHASE16-K
                    cm_multiplier=user_cm_mult,  # J-MC.15-PHASE16-K
                    # J-MC.AERO.TIER2.WIRE (2026-06-07) — Phase 16 K
                    # Tier-2 (10 new aero MC dispersion dimensions) reach
                    # the catalog-CSV path (the path 99% of catalog runs
                    # take). Closes the «dispersions reach RunRequest but
                    # never reach the simulator» gap that founded this
                    # wider sweep.
                    cy_multiplier=user_cy_mult,
                    clp_multiplier=user_clp_mult,
                    cnr_multiplier=user_cnr_mult,
                    cn_delta_multiplier=user_cn_delta_mult,
                    cm_delta_multiplier=user_cm_delta_mult,
                    cp_shift_m=user_cp_shift,
                    magnus_multiplier=user_magnus_mult,
                    base_drag_multiplier=user_base_drag_mult,
                    compressibility_multiplier=user_compressibility_mult,
                    fin_effectiveness_multiplier=user_fin_eff_mult,
                    fin_location=fin_location,
                    n_fins=n_fins,
                    fin_config=fin_config,
                    cn_delta=cn_d,
                    cm_delta=cm_d,
                    wing=wing,
                    # J-CATALOG-WIRE.1.DAMPING (2026-06-08) — damping
                    # interpolators reach the catalog-CSV path (the path
                    # 99% of catalog runs take). Closes the «catalog
                    # damping grid never reached AerodynamicsConfig» gap
                    # founded as MOCK_DEBT::catalog-damping-coeffs-runtime-
                    # wire-pending (Phase 1 of CATALOG_RUNTIME_WIRE_PLAN.md).
                    cmq=damping.cmq,
                    cnq=damping.cnq,
                    clp=damping.clp,
                    clnr=damping.clnr,
                    cyr=damping.cyr,
                    # J-CATALOG-WIRE.3.ROLL-AERO (2026-06-08) — roll-moment
                    # 3-D interpolator reaches the catalog-CSV path (the
                    # path 99% of catalog runs take). Closes the «catalog
                    # roll_aero_coeffs.csv never reached AerodynamicsConfig
                    # .cll_roll» gap founded as
                    # MOCK_DEBT::catalog-roll-aero-runtime-wire-pending
                    # (Phase 3 of CATALOG_RUNTIME_WIRE_PLAN.md).
                    cll_roll=roll_aero.cll_roll,
                    cd_delta=fin_drag.cd_interp,
                    cll_delta_2d=fin_res.cl_interp,
                    ch_delta_2d=fin_res.ch_interp,
                    # J-CATALOG-WIRE.4.CA-3D (2026-06-08) — Reynolds-aware
                    # CA pair reaches the catalog-CSV path (the path 99%
                    # of catalog runs take). When BOTH motor_on +
                    # motor_off are present the C++ side switches to
                    # mode B (motor-state table switch, CA_motor_multiplier
                    # suppressed); when only motor_on is wired, the C++
                    # uses mode A (single 3-D table + multiplier active).
                    # Closes the «38/38 ca_3d_coeffs_motor_{on,off}.csv
                    # silently dropped, ca_has_reynolds=False hard-wired»
                    # gap founded as
                    # MOCK_DEBT::catalog-ca-3d-runtime-wire-pending
                    # (Phase 4 of CATALOG_RUNTIME_WIRE_PLAN.md).
                    ca_3d_motor_on=ca_pair.ca_3d,
                    ca_3d_motor_off=ca_pair.ca_motor_off,
                    launcher_support_caa=launcher_support_caa.interpolator,
                )
                return model, AeroSourceReport(
                    source="catalog_csv",
                    grid_mach_count=len(grid.mach_axis),
                    grid_alpha_count=len(grid.alpha_axis),
                    csv_path=str(csv_abs),
                    user_ca_multiplier=user_mult,
                    fin_control_live=fin_live,
                    fin_cn_delta_per_rad=cn_slope,
                    fin_cm_delta_per_rad=cm_slope,
                    fin_yaw_moment_delta_per_rad=(
                        -cm_slope if cm_slope is not None else None
                    ),
                    s_ref_m2=preset.S_ref,
                    d_ref_m=preset.D_body,
                    damping_source=damping.source,
                    damping_csv_path=damping.csv_path,
                    damping_extended=damping.extended,
                    fin_cl_delta_per_rad=fin_res.cl_slope,
                    fin_ch_delta_per_rad=fin_res.ch_slope,
                    fin_cl_d_grid_present=fin_res.cl_d_grid_present,
                    fin_ch_d_grid_present=fin_res.ch_d_grid_present,
                    fin_drag_source=fin_drag.source,
                    fin_drag_csv_path=fin_drag.csv_path,
                    fin_drag_mach_count=fin_drag.grid_mach_count,
                    fin_drag_delta_count=fin_drag.grid_delta_count,
                    roll_aero_source=roll_aero.source,
                    roll_aero_csv_path=roll_aero.csv_path,
                    roll_aero_mach_count=roll_aero.grid_mach_count,
                    roll_aero_alpha_count=roll_aero.grid_alpha_count,
                    roll_aero_def_roll_count=roll_aero.grid_def_roll_count,
                    fin_roll_ctrl_slope_per_rad=roll_aero.ctrl_slope_per_rad,
                    ca_3d_source=ca_pair.source,
                    ca_3d_motor_on_csv_path=ca_pair.motor_on_csv_path,
                    ca_3d_motor_off_csv_path=ca_pair.motor_off_csv_path,
                    ca_3d_mach_count=ca_pair.grid_mach_count,
                    ca_3d_alpha_count=ca_pair.grid_alpha_count,
                    ca_3d_reynolds_count=ca_pair.grid_reynolds_count,
                    launcher_support_caa_source=launcher_support_caa.source,
                    launcher_support_caa_csv_path=launcher_support_caa.csv_path,
                    launcher_support_caa_mach_count=launcher_support_caa.mach_count,
                    launcher_support_caa_reynolds_count=(
                        launcher_support_caa.reynolds_count
                    ),
                )
            except (FileNotFoundError, ValueError):
                # Fall through to synthetic — the manifest claimed a CSV but
                # it's missing or malformed. Synthetic is the safe default.
                pass

    # ---- 3. Synthetic fall-back (legacy) -----------------------------------
    model = _synthetic_aero(
        preset,
        apply_high_mach_correction=apply_high_mach_correction,
        high_mach_cone_half_angle_deg=high_mach_cone_half_angle_deg,
        ca_multiplier=user_mult,
        cn_multiplier=user_cn_mult,  # J-MC.15-PHASE16-K
        cm_multiplier=user_cm_mult,  # J-MC.15-PHASE16-K
        # J-MC.AERO.TIER2.WIRE (2026-06-07) — Phase 16 K Tier-2 (10 new
        # aero MC dispersion dimensions) reach the synthetic fall-back
        # path. Synthetic is the only path for the wizard's
        # `aim9_lite`-class drafts on `aim9_lite`/`ZO_n` (no override,
        # no catalog CSV) — so this branch matters for MC studies on
        # blank drafts.
        cy_multiplier=user_cy_mult,
        clp_multiplier=user_clp_mult,
        cnr_multiplier=user_cnr_mult,
        cn_delta_multiplier=user_cn_delta_mult,
        cm_delta_multiplier=user_cm_delta_mult,
        cp_shift_m=user_cp_shift,
        magnus_multiplier=user_magnus_mult,
        base_drag_multiplier=user_base_drag_mult,
        compressibility_multiplier=user_compressibility_mult,
        fin_effectiveness_multiplier=user_fin_eff_mult,
        fin_location=fin_location,
        n_fins=n_fins,
        fin_config=fin_config,
        cn_delta=cn_d,
        cm_delta=cm_d,
        wing=wing,
        # J-CATALOG-WIRE.1.DAMPING — damping reaches the synthetic path
        # too. The catalog's damping CSV may still be present even when
        # the body Cd/Cn/Cm grid is missing or malformed — we use the real
        # damping over the synthetic body grid when available.
        cmq=damping.cmq,
        cnq=damping.cnq,
        clp=damping.clp,
        clnr=damping.clnr,
        cyr=damping.cyr,
        # J-CATALOG-WIRE.3.ROLL-AERO — roll-moment reaches the synthetic
        # path too. The catalog's roll_aero_coeffs.csv may still be
        # present even when the body Cd/Cn/Cm grid is missing or
        # malformed — we use the real roll table over the synthetic body
        # grid when available.
        cll_roll=roll_aero.cll_roll,
        cd_delta=fin_drag.cd_interp,
        cll_delta_2d=fin_res.cl_interp,
        ch_delta_2d=fin_res.ch_interp,
        # J-CATALOG-WIRE.4.CA-3D — Reynolds-aware CA pair reaches the
        # synthetic path too. The catalog's ca_3d_coeffs_motor_*.csv
        # may still be present even when the body Cd/Cn/Cm grid is
        # missing or malformed — we prefer the real Reynolds-aware CA
        # over the synthetic 2-D path when available.
        ca_3d_motor_on=ca_pair.ca_3d,
        ca_3d_motor_off=ca_pair.ca_motor_off,
        launcher_support_caa=launcher_support_caa.interpolator,
    )
    return model, AeroSourceReport(
        source="synthetic",
        grid_mach_count=6,  # mach axis length in _synthetic_aero
        grid_alpha_count=5,  # alpha axis length in _synthetic_aero
        user_ca_multiplier=user_mult,
        fin_control_live=fin_live,
        fin_cn_delta_per_rad=cn_slope,
        fin_cm_delta_per_rad=cm_slope,
        fin_yaw_moment_delta_per_rad=(-cm_slope if cm_slope is not None else None),
        s_ref_m2=preset.S_ref,
        d_ref_m=preset.D_body,
        damping_source=damping.source,
        damping_csv_path=damping.csv_path,
        damping_extended=damping.extended,
        fin_cl_delta_per_rad=fin_res.cl_slope,
        fin_ch_delta_per_rad=fin_res.ch_slope,
        fin_cl_d_grid_present=fin_res.cl_d_grid_present,
        fin_ch_d_grid_present=fin_res.ch_d_grid_present,
        fin_drag_source=fin_drag.source,
        fin_drag_csv_path=fin_drag.csv_path,
        fin_drag_mach_count=fin_drag.grid_mach_count,
        fin_drag_delta_count=fin_drag.grid_delta_count,
        roll_aero_source=roll_aero.source,
        roll_aero_csv_path=roll_aero.csv_path,
        roll_aero_mach_count=roll_aero.grid_mach_count,
        roll_aero_alpha_count=roll_aero.grid_alpha_count,
        roll_aero_def_roll_count=roll_aero.grid_def_roll_count,
        fin_roll_ctrl_slope_per_rad=roll_aero.ctrl_slope_per_rad,
        ca_3d_source=ca_pair.source,
        ca_3d_motor_on_csv_path=ca_pair.motor_on_csv_path,
        ca_3d_motor_off_csv_path=ca_pair.motor_off_csv_path,
        ca_3d_mach_count=ca_pair.grid_mach_count,
        ca_3d_alpha_count=ca_pair.grid_alpha_count,
        ca_3d_reynolds_count=ca_pair.grid_reynolds_count,
        launcher_support_caa_source=launcher_support_caa.source,
        launcher_support_caa_csv_path=launcher_support_caa.csv_path,
        launcher_support_caa_mach_count=launcher_support_caa.mach_count,
        launcher_support_caa_reynolds_count=(
            launcher_support_caa.reynolds_count
        ),
    )


def _linear_interp(xs: List[float], ys: List[float], x: float) -> float:
    """Linear interpolation matching ``PropulsionModel::linear_interp``.

    Returns 0.0 below ``xs[0]`` or above ``xs[-1]`` (fill_below = fill_above
    = 0). Assumes ``xs`` is strictly increasing — same invariant the
    C++ model enforces. Used by `_build_propulsion`'s hot-staging
    sum-of-curves merge (J-R7.11.7 Phase F.7) to evaluate the
    booster's + sustainer's thrust at each merged sample point.

    @req SR-DSN-MULTISTAGE-HOTSTAGING-001
    """
    n = len(xs)
    if n == 0:
        return 0.0
    if x <= xs[0] or x >= xs[-1]:
        return 0.0 if (x < xs[0] or x > xs[-1]) else (ys[0] if x == xs[0] else ys[-1])
    # Binary search the segment containing x.
    lo, hi = 0, n - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if xs[mid] <= x:
            lo = mid
        else:
            hi = mid
    x0, x1 = xs[lo], xs[hi]
    y0, y1 = ys[lo], ys[hi]
    if x1 == x0:
        return y0
    return y0 + (y1 - y0) * (x - x0) / (x1 - x0)


def _build_propulsion(
    preset: RocketPreset,
    propulsion_override: Optional[Any] = None,
    mass_override: Optional[Dict[str, Any]] = None,
) -> Tuple["m13_py.propulsion.IPropulsionSource", PropulsionSourceReport]:
    """J-R3.7.4 — Build the simulator's propulsion model.

    Two paths:

    * **Legacy solid (default)** — ``propulsion_override is None``.
      Returns a ``PropulsionModel`` built from the preset's CSV thrust
      curve, bit-exact with every pre-R3.7.4 call. The report carries
      summary stats integrated from the curve so the response is
      uniform.
    * **Liquid / hybrid pre-bake** — ``propulsion_override`` is a
      :class:`PropulsionOverride` Pydantic instance. Runs the real
      ``LiquidEngine`` / ``HybridEngine`` `.step()` loop offline via
      :mod:`propulsion_factory`, harvests the resulting curve, and
      feeds it to ``PropulsionModel`` with a nozzle exit area chosen
      to reproduce the SL/vac thrust split via altitude correction.

    @req SR-PROP-WIRE-001 SR-PROP-WIRE-002
    """
    if propulsion_override is None:
        # J-R7.7.5.17 — Legacy solid path.
        #
        # Single-stage rockets keep the historic semantics: integrate the
        # CSV thrust curve once and feed it to a single ``PropulsionModel``.
        # Multi-stage rockets concatenate per-stage curves with cumulative
        # time offsets (stage N starts at sum(stage[:N].burn_time_s)) so
        # the simulator's monotonic time integration sees uninterrupted
        # thrust across the staging boundary. The mass discontinuity at
        # separation is handled by the C++ ``MassPropertiesModel`` hook
        # in ``Simulator::step`` (J-R7.7.5.18) — propulsion stays smooth
        # by design, mass jumps abruptly.
        #
        # Inter-stage gaps (the "tail-off → ignition" region) are not
        # synthesised here because the simulator's separation hook fires
        # the instant the active stage's motor times out, snapping mass
        # to the post-jettison total. The next stage's thrust curve
        # picks up at the same wall-clock instant — there is no
        # zero-thrust frame in the steady-state of the integrator.
        # Operator-tunable interstage delays are an R8+ follow-up.
        propellant = float(preset.mass_propellant)
        if preset.is_multi_stage:
            times: List[float] = []
            thrusts: List[float] = []
            # J-FAULT.CAT5.MDOT-WIRE (2026-06-08) — parallel mdot
            # accumulator. Tracks the real fuel-burn rate across the
            # multi-stage assembly (cold / hot / parallel patterns)
            # so the runtime mass model sees the same shape the
            # operator authored in the catalog instead of the C++
            # thrust-proportional fallback (which assumes constant Isp
            # — wrong for hybrid + multi-pulse + dual-thrust archetypes).
            #
            # Same length + same time grid as ``thrusts`` after every
            # branch. Empty stages append a zero entry to keep the
            # invariant. When ANY stage lacks an mdot profile (legacy
            # rocket without column-3 in its CSV — not the case today
            # but possible after schema migration), the accumulator is
            # cleared and the ctor falls back to thrust-proportional.
            mdots: List[float] = []
            mdots_valid = True  # cleared when a stage carries no mdot
            propellant = 0.0  # recompute as sum of stage propellants
            active_core_start_s: Optional[float] = None
            for sidx, stage in enumerate(preset.stages):
                stage_times = list(stage.thrust_times_s)
                stage_thrusts = list(stage.thrust_profile_n)
                stage_mdots = list(stage.mdot_profile_kg_s)
                is_parallel = (
                    isinstance(stage.separation_mode, str)
                    and stage.separation_mode.lower() == "parallel"
                )
                if mdots_valid and not stage_mdots and len(stage_times) >= 2:
                    # A powered stage without an mdot profile ⇒ we
                    # cannot build a coherent merged mdot curve. Drop
                    # to the legacy thrust-proportional fallback.
                    mdots_valid = False
                if len(stage_times) < 2:
                    # J-R7.11.7 Phase F.7 — Coast / unpowered stage.
                    #
                    # Pre-Phase-F.7 we silently skipped these stages
                    # entirely, so the NEXT pulse's curve concatenated
                    # back-to-back with the previous pulse — a multi-
                    # pulse SRM like PAC-3 MSE showed three pulses in
                    # 4.5 s instead of the realistic 11.5 s. The fix:
                    # extend the merged curve by the GNC-authored elapsed-time
                    # condition for this unpowered phase. Catalog/Vehicle
                    # timers are deliberately not consulted.
                    logic = stage.gnc_separation_logic or {}
                    logic_elapsed = logic.get("elapsed_time_at_least_s")
                    coast_s = (
                        float(logic_elapsed)
                        if isinstance(logic_elapsed, (int, float))
                        and float(logic_elapsed) > 0.0
                        else stage.burn_time_s
                    )
                    if is_parallel:
                        raise ValueError(
                            "parallel strap-on must provide a powered thrust "
                            f"curve at stage {sidx + 1}"
                        )
                    active_core_start_s = times[-1] + 1e-9 if times else 0.0
                    if times and coast_s > 0.0:
                        # Insert two zero-thrust samples: one at
                        # seam+1ns (matching the existing nudge logic
                        # for monotonicity) and another at seam+coast_s.
                        # The C++ PropulsionModel will interpolate zero
                        # in between via `linear_interp` with 0 padding.
                        seam = times[-1]
                        times.append(seam + 1e-9)
                        thrusts.append(0.0)
                        times.append(seam + 1e-9 + coast_s)
                        thrusts.append(0.0)
                        # J-FAULT.CAT5.MDOT-WIRE — coast stage = zero
                        # mass flow at both seam samples (no burn).
                        if mdots_valid:
                            mdots.append(0.0)
                            mdots.append(0.0)
                    propellant += stage.mass_propellant
                    continue
                # Compute the offset so this stage's first sample lands
                # **strictly after** every previously-emitted timestamp.
                # The CSV thrust curves end at their last data point
                # (typically beyond the 10%-peak ``burn_time_s``); using
                # the actual last sample as the seam guarantees
                # monotonicity even when ``burn_time_s`` is lower.
                #
                # J-R7.11.5 Phase F — Cold-stage coast gap.
                # J-R7.11.7 Phase F.7 — Hot-staging sum-of-curves.
                #
                # The seam between this stage and the previous one is
                # controlled by ``stage.ignition_delay_s``:
                #
                #   * `ignition_delay_s == 0` (or None) — legacy zero-
                #     gap concatenation, bit-exact pre-Phase-F.
                #   * `ignition_delay_s > 0` — COLD staging with a coast
                #     interval. The sustainer's first sample anchors at
                #     `booster_end + delay`, producing a zero-thrust
                #     window of length `delay` where mass keeps dropping
                #     (booster jettisoned) but thrust is zero. PAC-3 MSE
                #     multi-pulse + HGV midcourse coasts use this.
                #   * `ignition_delay_s < 0` — HOT staging (Atlas-class
                #     motor overlap). Phase F.7 implements this as a
                #     **Python-side sum-of-curves**: the sustainer's
                #     thrust curve is shifted backwards into the
                #     booster's curve by |delay| seconds, and at each
                #     sample point in the overlap window the booster's
                #     instantaneous thrust is SUMMED with the sustainer's
                #     interpolated thrust. The merged curve is still a
                #     single monotonic time series consumed by the C++
                #     `PropulsionModel`, so the simulator hot path is
                #     unchanged — only the build-time curve construction
                #     becomes overlap-aware. This trades a small Python
                #     cost (linear in sample count) at preset assembly
                #     for zero C++ refactor and full numerical fidelity
                #     in the overlap window.
                #
                # Boundary conditions for hot staging:
                #   - sustainer_start_t = max(0, booster_seam + delay)
                #     (cannot anchor at negative time)
                #   - merged samples are the SORTED UNION of booster's
                #     existing samples + the shifted sustainer's samples
                #   - at each merged sample, total_thrust = booster_F(t)
                #     + sustainer_F(t - sustainer_start_t); sustainer's
                #     contribution is 0 outside its [start, start+burn]
                #     window
                #
                # @req SR-DSN-MULTISTAGE-HOTSTAGING-001
                ignition_delay_s = (
                    stage.ignition_delay_s if stage.ignition_delay_s is not None else 0.0
                )

                # J-R7.11.10 Phase F.10 — Strap-on parallel boosters.
                #
                # When `stage.separation_mode == 'parallel'`, this stage
                # is a STRAP-ON booster firing in parallel with the
                # core (the nearest preceding non-parallel record) from
                # that core's own start, not sequentially. For the usual
                # launch core this is t=0; a core reached after a lower
                # serial stage may start later and its strap-ons must follow
                # that same later clock.
                #
                # Phase F.10 leverages the F.7 sum-of-curves
                # infrastructure: shift the strap-on's curve to the owning
                # core's start (rather than after the core's seam) and
                # sum-merge with the existing accumulator. The curve shows
                # the dramatic Atlas-class thrust spike during the
                # boost phase (~3× core thrust for 2 strap-ons) and
                # the drop back to core-only thrust after strap-on
                # burnout.
                #
                # MASS handling uses the same ownership: the native mass
                # model scans parallel children of the active core, burns
                # each on the core's start clock, and drops the child's
                # full remaining mass at its own trigger without advancing
                # the core cursor.  Multiple contiguous strap-ons may share
                # one core; their clocks and one-shot guards remain distinct.
                #
                # @req SR-DSN-MULTISTAGE-STRAPON-001
                if is_parallel:
                    if active_core_start_s is None:
                        raise ValueError(
                            "parallel strap-on has no preceding core start "
                            f"at stage {sidx + 1}"
                        )
                    # Strap-on and owner share the same global start clock.
                    s_offset = active_core_start_s - stage_times[0]
                    shifted_s_times = [t + s_offset for t in stage_times]

                    EPS = 1e-9
                    union = {round(t / EPS) for t in times}
                    union.update(round(t / EPS) for t in shifted_s_times)
                    merged_times = sorted(t * EPS for t in union)
                    merged_thrusts = [
                        _linear_interp(times, thrusts, t)
                        + _linear_interp(shifted_s_times, stage_thrusts, t)
                        for t in merged_times
                    ]
                    # J-FAULT.CAT5.MDOT-WIRE — parallel strap-on
                    # sum-of-curves on mdot mirrors thrust: at each
                    # merged sample, total_mdot = core_mdot(t) +
                    # strapon_mdot(t).
                    merged_mdots: List[float] = []
                    if mdots_valid:
                        merged_mdots = [
                            _linear_interp(times, mdots, t)
                            + _linear_interp(shifted_s_times, stage_mdots, t)
                            for t in merged_times
                        ]
                    times.clear()
                    thrusts.clear()
                    times.extend(merged_times)
                    thrusts.extend(merged_thrusts)
                    if mdots_valid:
                        mdots.clear()
                        mdots.extend(merged_mdots)
                elif ignition_delay_s < 0.0 and times:
                    # Hot staging — sum-of-curves merge (Phase F.7).
                    seam = times[-1]
                    sustainer_start_t = max(0.0, seam + ignition_delay_s)
                    s_offset = sustainer_start_t - stage_times[0]
                    shifted_s_times = [t + s_offset for t in stage_times]

                    EPS = 1e-9
                    union = {round(t / EPS) for t in times}
                    union.update(round(t / EPS) for t in shifted_s_times)
                    merged_times = sorted(t * EPS for t in union)
                    merged_thrusts = [
                        _linear_interp(times, thrusts, t)
                        + _linear_interp(shifted_s_times, stage_thrusts, t)
                        for t in merged_times
                    ]
                    # J-FAULT.CAT5.MDOT-WIRE — hot staging sum-of-
                    # curves on mdot: booster + sustainer fuel-burn
                    # rates ADD during overlap, both jump to zero
                    # past their individual cutoffs.
                    merged_mdots_hot: List[float] = []
                    if mdots_valid:
                        merged_mdots_hot = [
                            _linear_interp(times, mdots, t)
                            + _linear_interp(shifted_s_times, stage_mdots, t)
                            for t in merged_times
                        ]
                    times.clear()
                    thrusts.clear()
                    times.extend(merged_times)
                    thrusts.extend(merged_thrusts)
                    if mdots_valid:
                        mdots.clear()
                        mdots.extend(merged_mdots_hot)
                    active_core_start_s = sustainer_start_t
                else:
                    # Cold staging (positive coast gap or zero).
                    gap_s = max(0.0, ignition_delay_s)
                    if times:
                        seam = times[-1]
                        offset = seam + gap_s + 1e-9 - stage_times[0]
                    else:
                        offset = -stage_times[0]  # first stage anchors at t=0
                    active_core_start_s = stage_times[0] + offset
                    # J-FAULT.CAT5.MDOT-WIRE — cold concat on mdot
                    # mirrors thrust (per-sample append). Guard for
                    # parallel-array length by appending the matching
                    # stage mdot at the same loop index.
                    if mdots_valid and len(stage_mdots) == len(stage_times):
                        for t_local, f_local, m_local in zip(
                            stage_times, stage_thrusts, stage_mdots
                        ):
                            t_global = t_local + offset
                            if times and t_global <= times[-1]:
                                t_global = times[-1] + 1e-9
                            times.append(t_global)
                            thrusts.append(f_local)
                            mdots.append(m_local)
                    else:
                        # Length mismatch (catalog corruption / direct
                        # construction without mdot) ⇒ drop to fallback.
                        if mdots_valid:
                            mdots_valid = False
                        for t_local, f_local in zip(stage_times, stage_thrusts):
                            t_global = t_local + offset
                            if times and t_global <= times[-1]:
                                t_global = times[-1] + 1e-9
                            times.append(t_global)
                            thrusts.append(f_local)
                propellant += stage.mass_propellant
        else:
            times = list(preset.thrust_times_s)
            thrusts = list(preset.thrust_profile_n)
            # J-FAULT.CAT5.MDOT-WIRE (2026-06-08) — single-stage path
            # carries the real mdot curve through to ``PropulsionModel
            # ``. Empty ⇒ legacy thrust-proportional auto-generation
            # in the C++ ctor (bit-exact pre-WIRE).
            mdots_single = list(preset.mdot_profile_kg_s)
        total_impulse = (
            sum(
                0.5 * (thrusts[i] + thrusts[i + 1]) * (times[i + 1] - times[i])
                for i in range(len(thrusts) - 1)
            )
            if len(times) >= 2
            else 0.0
        )
        # ``burn_time_s`` reflects the full multi-stage active-burn
        # duration when ``is_multi_stage`` so the report is honest about
        # the propulsion runtime (operators see "166 s burn" for
        # Falcon9_lite instead of just stage 1's 162 s).
        burn_time = (
            max(0.0, times[-1] - times[0])
            if preset.is_multi_stage and len(times) >= 2
            else float(preset.burn_time_s)
            if preset.burn_time_s
            else 0.0
        )
        avg_thrust = total_impulse / burn_time if burn_time > 0 else 0.0
        avg_isp = total_impulse / (propellant * _propulsion_factory.G0) if propellant > 0 else 0.0
        # J-FAULT.CAT5.MDOT-WIRE (2026-06-08) — pick the right mdot
        # series for the ctor:
        #
        # * Multi-stage path: ``mdots`` is populated by the per-
        #   branch assembly loop above; valid only when every stage
        #   carried a real mdot profile AND the parallel-array
        #   lengths match. ``mdots_valid=False`` ⇒ fall back to
        #   ``None`` (C++ thrust-proportional auto-generation, bit-
        #   exact pre-WIRE for legacy fixtures).
        # * Single-stage path: ``mdots_single`` comes from the
        #   preset (which was populated from the catalog CSV's
        #   column-2). Empty ⇒ fall back (test fixtures, mission
        #   templates).
        #
        # Length-mismatch guard prevents the C++ ctor from raising
        # on a partial array.
        mass_flow_data_opt: Optional[List[float]]
        if preset.is_multi_stage:
            if mdots_valid and len(mdots) == len(times) and len(mdots) >= 2:
                mass_flow_data_opt = mdots
            else:
                mass_flow_data_opt = None
        else:
            if len(mdots_single) == len(times) and len(mdots_single) >= 2:
                mass_flow_data_opt = mdots_single
                # J-R7.34.MASS — align the single-stage mdot envelope with
                # the active `mass_propellant` source (which may include a
                # single-stage `mass_override.wet - dry`). When a user edits
                # wet/dry masses, the legacy `mdot_profile_kg_s` from the
                # catalog still encodes the old total propellant. Without this
                # normalization, the consumed propellant stays at the catalog
                # value and the runtime residual mass never reaches the new
                # dry mass target, re-introducing the F12 regression.
                if mass_override:
                    mdot_integral = sum(
                        0.5 * (mdots_single[i] + mdots_single[i + 1]) * (times[i + 1] - times[i])
                        for i in range(len(times) - 1)
                    )
                    if mdot_integral > 0.0:
                        scale = propellant / mdot_integral
                        if scale > 0.0 and scale != 1.0:
                            mass_flow_data_opt = [v * scale for v in mdots_single]
            else:
                mass_flow_data_opt = None

        # J-PROP.NOZZLE-EXIT — explicit altitude correction for the solid
        # path. The booster stage's authored ``nozzle_exit_area_m2`` (from
        # the catalog ``stages[].solid`` block or the wizard's Propulsion
        # composer) drives the textbook correction
        # ``F_alt = F_SL + (P_SL - P_amb)·A_exit`` over the concatenated
        # thrust curve. 0.0 ⇒ correction stays DISABLED, byte-for-byte
        # identical to the pre-J-PROP.NOZZLE-EXIT constant-thrust path for
        # every rocket that omits the field. Multi-stage stacks use the
        # booster's exit area for the single PropulsionModel — upper stages
        # ignite near-vacuum (P_amb ≈ 0) where A_exit barely moves thrust.
        solid_exit_area = preset.stages[0].nozzle_exit_area_m2 if preset.stages else 0.0
        solid_exit_pressure = (
            preset.stages[0].nozzle_exit_pressure_pa
            if preset.stages and preset.stages[0].nozzle_exit_pressure_pa is not None
            else _propulsion_factory.P_SL
        )
        propulsion = m13_py.propulsion.PropulsionModel(
            time_data=times,
            thrust_data=thrusts,
            propellant_mass=propellant,
            mass_flow_data=mass_flow_data_opt,
            nozzle_exit_area=solid_exit_area,
            reference_pressure=solid_exit_pressure,
            altitude_correction_enabled=solid_exit_area > 0.0,
        )
        report = PropulsionSourceReport(
            kind="solid",
            burn_time_s=burn_time,
            total_impulse_Ns=total_impulse,
            avg_thrust_sl_N=avg_thrust,
            avg_isp_s=avg_isp,
            nozzle_exit_area_m2=solid_exit_area,
            propellant_initial_kg=propellant,
            propellant_consumed_kg=propellant,
        )
        return propulsion, report

    # J-PROP.B.4 — Air-breathing LIVE deck (turbofan / turbojet). Unlike the
    # liquid/hybrid pre-bake (which harvests a static curve), this returns a
    # live AirBreathingDeckEngine (IPropulsionSource) so the simulator can
    # modulate thrust each tick — the basis for autothrottle / speed-hold.
    if propulsion_override.kind in ("turbofan", "turbojet"):
        ab = propulsion_override.airbreathing
        fuel_kg = propulsion_override.propellant_mass_kg
        if propulsion_override.kind == "turbofan":
            spec = m13_py.propulsion.turbofan_deck_spec(
                max_thrust_n=ab.max_thrust_n, fuel_mass_kg=fuel_kg
            )
        else:
            spec = m13_py.propulsion.turbojet_deck_spec(
                max_thrust_n=ab.max_thrust_n, fuel_mass_kg=fuel_kg
            )
        # Apply optional operator overrides on top of the engine-class defaults.
        spec.idle_throttle = ab.idle_throttle
        spec.ram_max = ab.ram_max
        if ab.tsfc_kg_per_n_s is not None:
            spec.tsfc_kg_per_n_s = ab.tsfc_kg_per_n_s
        if ab.lapse_exponent is not None:
            spec.lapse_exponent = ab.lapse_exponent
        if ab.ram_coeff_per_mach is not None:
            spec.ram_coeff_per_mach = ab.ram_coeff_per_mach
        engine = m13_py.propulsion.AirBreathingDeckEngine(spec)
        # Derive a nominal full-throttle burn time for the report (Rule #37):
        # t_burn ≈ fuel / (max_thrust · TSFC). Not hardcoded.
        mdot_full = ab.max_thrust_n * spec.tsfc_kg_per_n_s
        burn_time = fuel_kg / mdot_full if mdot_full > 0.0 else 0.0
        report = PropulsionSourceReport(
            kind=propulsion_override.kind,
            burn_time_s=burn_time,
            total_impulse_Ns=ab.max_thrust_n * burn_time,
            avg_thrust_sl_N=ab.max_thrust_n,
            avg_isp_s=(1.0 / (spec.tsfc_kg_per_n_s * 9.80665))
            if spec.tsfc_kg_per_n_s > 0.0
            else 0.0,
            nozzle_exit_area_m2=0.0,
            propellant_initial_kg=fuel_kg,
            propellant_consumed_kg=fuel_kg,
        )
        return engine, report

    # J-PROP.A.4 — physics ramjet/scramjet (R10) LIVE source. Thrust is
    # flight-condition dependent (inlet→combustor→nozzle thermo model), so there
    # is no fixed curve nor SL static rating — the real numbers come from the run
    # telemetry. Reachable in the SIM (design_only models — not flight).
    if propulsion_override.kind in ("ramjet", "scramjet"):
        ph = propulsion_override.physics
        fuel_kg = propulsion_override.propellant_mass_kg
        if propulsion_override.kind == "ramjet":
            spec = m13_py.propulsion.reference_meteor_ramjet_spec(
                fuel_mass_kg=fuel_kg, capture_area_m2=ph.capture_area_m2
            )
            engine = m13_py.propulsion.RamjetEngineSource(spec)
        else:
            spec = m13_py.propulsion.reference_x43_scramjet_spec(
                fuel_mass_kg=fuel_kg, capture_area_m2=ph.capture_area_m2
            )
            engine = m13_py.propulsion.ScramjetEngineSource(spec)
        report = PropulsionSourceReport(
            kind=propulsion_override.kind,
            burn_time_s=0.0,  # depends on the flight profile, not a curve
            total_impulse_Ns=0.0,
            avg_thrust_sl_N=0.0,  # air-breather: no sea-level static rating
            avg_isp_s=0.0,
            nozzle_exit_area_m2=0.0,
            propellant_initial_kg=fuel_kg,
            propellant_consumed_kg=fuel_kg,
        )
        return engine, report

    # Override path — pre-bake the real engine into a curve.
    if propulsion_override.kind == "liquid":
        liquid = propulsion_override.liquid
        spec = _propulsion_factory.build_liquid_spec(
            name=liquid.name,
            mode=liquid.mode,
            nominal_thrust_sl_N=liquid.nominal_thrust_sl_N,
            nominal_thrust_vac_N=liquid.nominal_thrust_vac_N,
            isp_sl_s=liquid.isp_sl_s,
            isp_vac_s=liquid.isp_vac_s,
            min_throttle=liquid.min_throttle,
            max_throttle=liquid.max_throttle,
            throttle_rate_per_s=liquid.throttle_rate_per_s,
            pump_spool_tau_s=liquid.pump_spool_tau_s,
            mixture_ratio=liquid.mixture_ratio,
            nominal_chamber_pressure_Pa=liquid.nominal_chamber_pressure_Pa,
            throat_area_m2=liquid.throat_area_m2,
            thrust_coefficient_cf=liquid.thrust_coefficient_cf,
        )
        # J-R3.7.4-THROTTLE — translate the Pydantic profile (if any)
        # into the factory's `_ThrottleSampler`. None ⇒ legacy scalar
        # path, bit-exact-preserved.
        throttle_sampler = None
        if liquid.throttle_profile is not None:
            throttle_sampler = _propulsion_factory._ThrottleSampler(
                time_s=liquid.throttle_profile.time_s,
                throttle=liquid.throttle_profile.throttle,
                interp=liquid.throttle_profile.interp,
            )
        time_data, thrust_data, mflow_data, summary = _propulsion_factory.simulate_liquid_burn(
            spec,
            propulsion_override.propellant_mass_kg,
            throttle_command=liquid.throttle_command,
            throttle_profile=throttle_sampler,
            dt=propulsion_override.dt,
            max_duration_s=propulsion_override.max_duration_s,
        )
        # The Simulator's PropulsionModel applies altitude correction via
        # F_alt = F_base + (P_ref - P_amb) * A_exit. We baked at SL so
        # P_ref = 101325 Pa and A_exit = (F_vac - F_SL) / 101325. The
        # pybind PropulsionModel constructor takes config fields as
        # kwargs (no separate PropulsionConfig class is exposed).
        propulsion = m13_py.propulsion.PropulsionModel(
            time_data=time_data,
            thrust_data=thrust_data,
            mass_flow_data=mflow_data,
            propellant_mass=propulsion_override.propellant_mass_kg,
            nozzle_exit_area=summary.nozzle_exit_area_m2,
            reference_pressure=_propulsion_factory.P_SL,
            altitude_correction_enabled=summary.nozzle_exit_area_m2 > 0.0,
        )
        report = PropulsionSourceReport(
            kind="liquid",
            burn_time_s=summary.burn_time_s,
            total_impulse_Ns=summary.total_impulse_Ns,
            avg_thrust_sl_N=summary.avg_thrust_sl_N,
            avg_isp_s=summary.avg_isp_s,
            nozzle_exit_area_m2=summary.nozzle_exit_area_m2,
            propellant_initial_kg=propulsion_override.propellant_mass_kg,
            propellant_consumed_kg=summary.propellant_consumed_kg,
            reached_steady_state=summary.reached_steady_state,
            used_throttle_profile=summary.used_throttle_profile,
            profile_waypoints=summary.profile_waypoints,
            min_throttle_commanded=summary.min_throttle_commanded,
            max_throttle_commanded=summary.max_throttle_commanded,
            cutoff_below_min_throttle_count=summary.cutoff_below_min_throttle_count,
        )
        return propulsion, report

    # propulsion_override.kind == "hybrid"
    hybrid = propulsion_override.hybrid
    spec = _propulsion_factory.build_hybrid_spec(
        name=hybrid.name,
        fuel_density_kg_m3=hybrid.fuel_density_kg_m3,
        grain_outer_radius_m=hybrid.grain_outer_radius_m,
        grain_length_m=hybrid.grain_length_m,
        initial_port_radius_m=hybrid.initial_port_radius_m,
        regression_a_m_s=hybrid.regression_a_m_s,
        regression_n=hybrid.regression_n,
        regression_m=hybrid.regression_m,
        isp_sl_lean_s=hybrid.isp_sl_lean_s,
        isp_sl_design_s=hybrid.isp_sl_design_s,
        isp_sl_rich_s=hybrid.isp_sl_rich_s,
        isp_vac_lean_s=hybrid.isp_vac_lean_s,
        isp_vac_design_s=hybrid.isp_vac_design_s,
        isp_vac_rich_s=hybrid.isp_vac_rich_s,
        of_lean=hybrid.of_lean,
        of_design=hybrid.of_design,
        of_rich=hybrid.of_rich,
        max_ox_flow_kg_s=hybrid.max_ox_flow_kg_s,
    )
    time_data, thrust_data, mflow_data, summary = _propulsion_factory.simulate_hybrid_burn(
        spec,
        propulsion_override.propellant_mass_kg,
        oxidizer_flow_command_kg_s=hybrid.oxidizer_flow_command_kg_s,
        dt=propulsion_override.dt,
        max_duration_s=propulsion_override.max_duration_s,
    )
    propulsion = m13_py.propulsion.PropulsionModel(
        time_data=time_data,
        thrust_data=thrust_data,
        mass_flow_data=mflow_data,
        propellant_mass=propulsion_override.propellant_mass_kg,
        nozzle_exit_area=summary.nozzle_exit_area_m2,
        reference_pressure=_propulsion_factory.P_SL,
        altitude_correction_enabled=summary.nozzle_exit_area_m2 > 0.0,
    )
    report = PropulsionSourceReport(
        kind="hybrid",
        burn_time_s=summary.burn_time_s,
        total_impulse_Ns=summary.total_impulse_Ns,
        avg_thrust_sl_N=summary.avg_thrust_sl_N,
        avg_isp_s=summary.avg_isp_s,
        nozzle_exit_area_m2=summary.nozzle_exit_area_m2,
        propellant_initial_kg=propulsion_override.propellant_mass_kg,
        propellant_consumed_kg=(summary.fuel_consumed_kg + summary.oxidizer_consumed_kg),
        burned_to_grain_outer=summary.burned_to_grain_outer,
    )
    return propulsion, report


def _mass_properties(preset: RocketPreset) -> "m13_py.mass_properties.MassPropertiesModel":
    """J-R7.7.5.16 — Wire the preset's per-stage mass / CG / inertia into
    the C++ ``MassPropertiesModel``.

    Pre-J-R7.7.5.16 this built a 1-element ``stages`` list from
    ``preset.mass_dry`` + ``preset.burn_time_s`` etc. — which silently
    truncated multi-stage rockets to their booster only (Rule #16
    violation, F12 fault class). The new path iterates over
    ``preset.stages`` so the C++ side sees the full vehicle stack and
    advances ``current_stage_idx`` at every separation event.

    Single-stage rockets remain bit-exact: ``preset.stages`` always has
    length ≥ 1 (the ``__post_init__`` synthesises a single stage from
    the scalar fields when the caller didn't pass one explicitly), and
    the C++ guard ``current_stage_idx_ >= num_stages() - 1`` blocks any
    spurious separation attempt for length-1 stacks.

    The default ``SeparationTrigger.Burnout`` matches the C++ side's
    enum default — every non-final stage separates the moment its motor
    burns out, which is the correct behaviour for the boost+sustainer
    and boost+warhead profiles in the catalog. Bespoke separation
    fallback is available only for Burnout or Manual; composite predicates
    arrive through the signed GNC policy.

    @req SR-DSN-MULTISTAGE-WIRE-001
    """
    SepTrigger = m13_py.mass_properties.SeparationTrigger
    trigger_map = {
        "Burnout": SepTrigger.Burnout,
        "Manual": SepTrigger.Manual,
    }
    # J-R7.11.8 + J-R7.11.11 Phase F.8/F.11 — Map the wizard's
    # separation_mode string (captured on Page 1.3 Advanced staging
    # block) to the C++ enum. Default Cold preserves pre-Phase-F.8
    # bit-exactness for every legacy run.
    SepMode = m13_py.mass_properties.SeparationMode
    mode_map = {
        "cold": SepMode.Cold,
        "hot": SepMode.Hot,
        "fairing": SepMode.Fairing,
        "droptank": SepMode.DropTank,  # alt-spelling used in catalog YAML migration
        "drop_tank": SepMode.DropTank,
        "mirv": SepMode.MIRV,
        "parallel": SepMode.Parallel,
    }
    # J-R7.31.25 (2026-05-25) — Map the wizard's `role` string (captured
    # on Page 1.3 Advanced staging block) to the C++ StageRole enum.
    # Default `Implicit` preserves bit-exact behaviour for every
    # pre-J-R7.31.25 run (StagePreset.role defaults to None → Implicit).
    # Storage-only today: see StageRole docstring in mass_properties.hpp
    # for the storage-only rationale. The string keys match the
    # canonical lowercase taxonomy from `shared/schemas/enums/vehicle.yaml`.
    #
    # @req SR-DSN-MULTISTAGE-ROLE-001 Rule #16 G2 closure
    Role = m13_py.mass_properties.StageRole
    role_map = {
        "boost": Role.Boost,
        "sustain": Role.Sustain,
        "cruise": Role.Cruise,
        "terminal": Role.Terminal,
        "coast": Role.Coast,
        "payload_bus": Role.PayloadBus,
        "spacer": Role.Spacer,
        "kick_motor": Role.KickMotor,
    }
    interpolation_map = {
        "cholesky_spd":
            m13_py.mass_properties.InertiaInterpolation.CholeskyFactors,
        "linear_tensor":
            m13_py.mass_properties.InertiaInterpolation.LinearTensor,
    }
    if preset.inertia_interpolation not in interpolation_map:
        raise ValueError(
            f"unsupported inertia_interpolation="
            f"{preset.inertia_interpolation!r}"
        )

    stage_dicts: List[Dict[str, Any]] = []
    for idx, stage in enumerate(preset.stages):
        if stage.separation_trigger not in trigger_map:
            raise ValueError(
                f"stage {stage.name!r} uses retired separation trigger "
                f"{stage.separation_trigger!r}; compile the condition in GNC"
            )
        trigger = trigger_map[stage.separation_trigger]
        # ``burn_time_s`` is the catalog/reporting characteristic obtained
        # from the 10%-of-peak crossing.  The mass model, however, owns the
        # physical depletion and separation clock, so it must receive the
        # authored curve endpoint when a curve exists.  Sending the
        # characteristic time here made every long-tail solid stage lose
        # mass authority and become separation-eligible before its curve
        # ended.  Direct-construction fixtures without a curve retain their
        # explicit scalar burn time.
        physical_depletion_time_s = float(stage.burn_time_s)
        if stage.thrust_times_s:
            physical_depletion_time_s = float(stage.thrust_times_s[-1])
            if (
                not math.isfinite(physical_depletion_time_s)
                or physical_depletion_time_s < 0.0
            ):
                raise ValueError(
                    f"stage {stage.name!r} has an invalid physical "
                    f"depletion time {physical_depletion_time_s!r}"
                )
        # J-R7.11.8 + J-R7.11.11 Phase F.8/F.11 — Map the operator's
        # separation_mode string to the C++ enum. Default Cold so
        # legacy single-stage and pre-Phase-F.8 multi-stage drafts
        # are bit-exact.
        sep_mode_str = (stage.separation_mode or "cold").lower()
        sep_mode_enum = mode_map.get(sep_mode_str, SepMode.Cold)
        # J-R7.31.25 (2026-05-25) — Map the operator's role string to
        # the C++ StageRole enum. Default Implicit so legacy stages
        # (StagePreset.role is None) round-trip bit-exact.
        # @req SR-DSN-MULTISTAGE-ROLE-001 Rule #16 G2 closure
        role_str = (stage.role or "").lower() if stage.role else ""
        role_enum = role_map.get(role_str, Role.Implicit)
        logic = stage.gnc_separation_logic
        if logic is not None and not isinstance(logic, dict):
            raise ValueError(
                f"stage {stage.name!r} has a non-object GNC separation policy"
            )

        stage_dicts.append(
            dict(
                stage_id=idx + 1,
                name=stage.name,
                mass_dry=stage.mass_dry,
                mass_propellant=stage.mass_propellant,
                Ixx_full=stage.inertia_full[0],
                Iyy_full=stage.inertia_full[1],
                Izz_full=stage.inertia_full[2],
                Ixx_empty=stage.inertia_dry[0],
                Iyy_empty=stage.inertia_dry[1],
                Izz_empty=stage.inertia_dry[2],
                xcg_full=stage.xcg_full,
                xcg_empty=stage.xcg_dry,
                burn_time=physical_depletion_time_s,
                has_motor=stage.has_motor,
                separation_trigger=trigger,
                separation_mode=sep_mode_enum,
                role=role_enum,
                inertia_interpolation=interpolation_map[
                    preset.inertia_interpolation
                ],
            )
        )
        if stage.length_m is not None and stage.length_m > 0.0:
            stage_dicts[-1]["length_m"] = float(stage.length_m)
        if logic is not None:
            qbar = logic.get("dynamic_pressure_below_pa")
            elapsed = logic.get("elapsed_time_at_least_s")
            vertical = logic.get("vertical_velocity_below_m_s")
            stage_dicts[-1].update(
                gnc_separation_logic_enabled=True,
                gnc_minimum_stage_elapsed_s=float(
                    logic["minimum_stage_elapsed_s"]
                ),
                gnc_dynamic_pressure_enabled=qbar is not None,
                gnc_dynamic_pressure_below_pa=(
                    float(qbar) if qbar is not None else 0.0
                ),
                gnc_elapsed_time_enabled=elapsed is not None,
                gnc_elapsed_time_at_least_s=(
                    float(elapsed) if elapsed is not None else 0.0
                ),
                gnc_vertical_velocity_enabled=vertical is not None,
                gnc_vertical_velocity_below_m_s=(
                    float(vertical) if vertical is not None else 0.0
                ),
                gnc_burnout_enabled=bool(logic.get("burnout_enabled", False)),
                gnc_stop_control_to_belt_s=float(
                    logic["stop_control_to_belt_s"]
                ),
                gnc_belt_to_push_s=float(logic["belt_to_push_s"]),
                gnc_push_to_separation_s=float(
                    logic["push_to_separation_s"]
                ),
            )

    semantics = (
        m13_py.mass_properties.StageMassSemantics.ConfigurationSnapshots
        if uses_configuration_snapshots(preset.stage_mass_semantics)
        else m13_py.mass_properties.StageMassSemantics.ComponentStack
    )
    return m13_py.mass_properties.MassPropertiesModel(
        stages=stage_dicts,
        stage_mass_semantics=semantics,
    )


# ---------------------------------------------------------------------------
# R3.8.8 — TPS material presets.
#
# Numbers are textbook values; documented inline so anyone reading
# `presets.py` doesn't have to chase the SR row.
# ---------------------------------------------------------------------------
_ABLATION_MATERIALS = {
    "carbon-carbon": dict(
        heat_of_ablation_J_kg=2.0e7,
        density_kg_m3=1750.0,
        efficiency=0.7,
        mode="sublimation",
    ),
    "pica": dict(
        heat_of_ablation_J_kg=4.5e7,
        density_kg_m3=240.0,
        efficiency=0.6,
        mode="charring",
        t_pyrolysis_K=870.0,
    ),
    "silica-phenolic": dict(
        heat_of_ablation_J_kg=8.0e6,
        density_kg_m3=1600.0,
        efficiency=0.55,
        mode="sublimation",
    ),
    "cork": dict(
        heat_of_ablation_J_kg=4.0e6,
        density_kg_m3=250.0,
        efficiency=0.5,
        mode="sublimation",
    ),
}

_ABLATION_MATERIAL_KIND_MAP = {
    "carbon-carbon": m13_py.sim.AblationMaterialKind.CarbonCarbon,
    "pica": m13_py.sim.AblationMaterialKind.Pica,
    "silica-phenolic": m13_py.sim.AblationMaterialKind.SilicaPhenolic,
    "cork": m13_py.sim.AblationMaterialKind.Cork,
}


def _build_ablation_model(
    preset: RocketPreset,
    *,
    material: str,
    tps_thickness_mm: float,
) -> "m13_py.ablation.AblationModel":
    """R3.8.8 — Construct an AblationModel from a material preset name.

    The geometry is derived from the same preset that drives the rest
    of the simulator so the nose position lines up with the CG/inertia
    bookkeeping. ``tps_thickness_mm`` is informational on this side —
    the C++ model integrates recession unbounded; the wizard reads the
    fraction-remaining at the end of the run via
    ``AblationModel.fraction_remaining(recession_limit_m)``.
    """
    if material not in _ABLATION_MATERIALS:
        raise ValueError(
            f"Unknown ablation material '{material}'. Known: {sorted(_ABLATION_MATERIALS)}"
        )

    spec = _ABLATION_MATERIALS[material]
    mat = m13_py.ablation.AblationMaterial()
    mat.heat_of_ablation_J_kg = spec["heat_of_ablation_J_kg"]
    mat.density_kg_m3 = spec["density_kg_m3"]
    mat.efficiency = spec["efficiency"]
    if spec["mode"] == "charring":
        mat.mode = m13_py.ablation.AblationMode.Charring
        mat.t_pyrolysis_K = spec.get("t_pyrolysis_K", 870.0)
    else:
        mat.mode = m13_py.ablation.AblationMode.Sublimation

    # Nose tip sits at the rocket's xcg_full (a reasonable proxy for
    # "tip position in body frame" given how the synthetic geometry
    # tables here are normalised — the preset library defines its
    # body-X coordinate origin at the booster CG).
    geom = m13_py.ablation.AblationGeometry()
    geom.x_nose_m = preset.xcg_full
    geom.exposed_area_m2 = max(preset.S_ref * 0.20, 1e-4)  # ~20 % is the cap
    geom.total_mass_initial_kg = preset.mass_dry + preset.mass_propellant

    return m13_py.ablation.AblationModel(mat, geom)


def _configure_per_stage_ablation(
    sim: "m13_py.sim.Simulator",
    preset: RocketPreset,
    *,
    enable_ablation: bool,
    ablation_material: str,
    tps_thickness_mm: float,
    nose_radius_m: float,
) -> None:
    """Attach the complete index-aligned TPS contract to ``sim``.

    A per-stage slot carries the model *and* every value needed by its
    physics/reporting contract. ``None`` is a meaningful model slot: TPS is
    disabled on that stage and the simulator must swap to no model at the
    boundary. The rocket-level tuple remains the inheritance source for
    stages that do not explicitly enable their own thermal block.

    @req SR-DSN-MULTISTAGE-THERMAL-001 Rule #13 Rule #16 Rule #36 Rule #99
    """
    if not preset.stages:
        return

    any_stage_thermal = any(
        isinstance(stage.thermal, dict)
        and bool(stage.thermal.get("enable_ablation"))
        for stage in preset.stages
    )
    if not enable_ablation and not any_stage_thermal:
        return

    models: List[Any] = []
    nose_radii_m: List[float] = []
    tps_thicknesses_m: List[float] = []
    material_kinds: List[Any] = []

    for stage_idx, stage in enumerate(preset.stages):
        stage_thermal = stage.thermal if isinstance(stage.thermal, dict) else None
        if stage_thermal is not None:
            # An authored stage block has priority in both directions: an
            # explicit false must be able to disable a stage even when the
            # rocket-level compatibility toggle is true.
            stage_enabled = bool(stage_thermal.get("enable_ablation", False))
            stage_material = str(
                stage_thermal.get("ablation_material", ablation_material)
            )
            stage_thickness_mm = float(
                stage_thermal.get("tps_thickness_mm", tps_thickness_mm)
            )
            stage_nose_radius_m = float(
                stage_thermal.get("nose_radius_m", nose_radius_m)
            )
        elif enable_ablation:
            stage_enabled = True
            stage_material = ablation_material
            stage_thickness_mm = tps_thickness_mm
            stage_nose_radius_m = nose_radius_m
        else:
            stage_enabled = False
            # Preserve authored identity metadata even for a disabled slot;
            # it is never reported as active unless a model is attached.
            stage_material = str(
                (stage_thermal or {}).get("ablation_material", ablation_material)
            )
            stage_thickness_mm = float(
                (stage_thermal or {}).get("tps_thickness_mm", tps_thickness_mm)
            )
            stage_nose_radius_m = float(
                (stage_thermal or {}).get("nose_radius_m", nose_radius_m)
            )

        if stage_material not in _ABLATION_MATERIAL_KIND_MAP:
            raise ValueError(
                "Unknown per-stage ablation material "
                f"'{stage_material}' at stage {stage_idx}."
            )

        models.append(
            _build_ablation_model(
                preset,
                material=stage_material,
                tps_thickness_mm=stage_thickness_mm,
            )
            if stage_enabled
            else None
        )
        nose_radii_m.append(stage_nose_radius_m)
        tps_thicknesses_m.append(stage_thickness_mm * 1e-3)
        material_kinds.append(_ABLATION_MATERIAL_KIND_MAP[stage_material])

    sim.set_per_stage_ablation_models(
        models,
        nose_radii_m,
        tps_thicknesses_m,
        material_kinds,
    )


_STABILIZATION_MODE_MAP: Dict[str, "m13_py.sim.StabilizationMode"] = {
    "fin": m13_py.sim.StabilizationMode.Fin,
    "spin": m13_py.sim.StabilizationMode.Spin,
    "tvc": m13_py.sim.StabilizationMode.Tvc,
    "rcs": m13_py.sim.StabilizationMode.Rcs,
}


def _build_spin_model(
    *,
    body_diameter_m: float,
    magnus_coefficient: float,
    rolling_damping_coefficient: float,
    # J-MC.AERO.TIER2.MAGNUS-WIRE (2026-06-07) — Phase 16 K Tier-2
    # dispersion multiplier on the Magnus force coefficient. The
    # AerodynamicsConfig.Magnus_multiplier field (set by Phase 16 K)
    # was captured-but-inert in the aero compute path because the
    # Magnus moment lives HERE in SpinStabilizationModel. This kwarg
    # closes the wire: the operator (or MC sampler) sets
    # `RunRequest.magnus_multiplier`, app.run_sim forwards it to
    # build_simulator_with_aero_report, which forwards it to this
    # helper, which writes spec.magnus_multiplier, which scales
    # (C_Y_p, C_Z_p) inside evaluate(). Default 1.0 ⇒ bit-exact
    # pre-J-MC.AERO.TIER2.MAGNUS-WIRE (Rule #20). Envelope [0.1, 10.0]
    # enforced on the C++ side (Rule #13).
    magnus_multiplier: float = 1.0,
) -> "m13_py.spin.SpinStabilizationModel":
    """R3.8.9 — Construct a SpinStabilizationModel from wizard inputs.

    The Magnus + Sg formulas need geometry (D, S_ref) and aero
    coefficients; everything else uses the model's documented defaults
    so the wizard surface stays minimal. ``S_ref`` is left at 0 so the
    simulator auto-derives π·D²/4 inside ``compute_derivative``.

    Inertia values come from a slender-body assumption tied to the
    body diameter — a 5\" shell and a 0.5 m sounding rocket are at
    different ends of the spectrum but both fall in the realistic
    band the model expects (I_x ≪ I_y). For wizard-driven runs we
    treat I_x as 0.05 × (D / 0.127)² and I_y as 10 × I_x — adequate
    for the trajectory delta the headline spec asserts. A future R3.x
    follow-up can surface these to the user.

    J-MC.AERO.TIER2.MAGNUS-WIRE (2026-06-07): the magnus_multiplier
    kwarg propagates the Phase 16 K Tier-2 dispersion knob into the
    spec so it actually scales the Magnus force inside evaluate()
    (was captured-but-inert in the aero compute path before this).

    @req SR-AER-SPIN-005
    """

    spec = m13_py.spin.SpinStabilizationSpec()
    spec.name = "wizard_spin_spec"
    spec.body_diameter_m = body_diameter_m
    spec.reference_area_m2 = 0.0  # auto-derive π D²/4 in the simulator

    # Slender-body inertia surrogate, tied to the body diameter so
    # bigger calibre = bigger inertia, with I_y = 10·I_x (a typical
    # ratio for a long thin shell).
    diameter_factor = (body_diameter_m / 0.127) ** 2
    spec.I_x_kg_m2 = 0.05 * diameter_factor
    spec.I_y_kg_m2 = 0.50 * diameter_factor

    spec.magnus_coeff_y_per_rad = magnus_coefficient
    spec.magnus_coeff_z_per_rad = magnus_coefficient
    spec.pitching_moment_coeff_alpha = 2.5  # default; not exposed to wizard
    spec.rolling_damping_coeff = rolling_damping_coefficient
    # J-MC.AERO.TIER2.MAGNUS-WIRE (2026-06-07) — set the dispersion
    # scale before ctor validation. The C++ ctor enforces [0.1, 10.0]
    # (Rule #13 fail-loud).
    spec.magnus_multiplier = float(magnus_multiplier)

    return m13_py.spin.SpinStabilizationModel(spec)


# ---------------------------------------------------------------------------
# J-R7.21.21-F3 — Launcher config auto-sizing (Rule #16 / #36 physics fix)
# ---------------------------------------------------------------------------
#
# Page 2.3's LauncherTypePicker chooses an archetype, but the per-archetype
# ``launcher_config`` authoring form is deferred (MOCK_DEBT
# ``launcher-config-form-deferred``, J-R7.21.16), so
# ``mission.draft.launchMode.launcher_config`` is empty. Pre-fix the simulator
# then built every launcher at its CANONICAL defaults — a 5 m rocket launched
# from a 1 m tube, a 0.3 m rocket from the 9.5 m default rail — physically
# wrong, and divergent from the 3D preview, which already auto-scales the
# launcher to the rocket (``web/src/composers/launcherScale.ts``, render-only).
#
# This closes that gap on the SIM side: when no explicit config is authored,
# the launcher's DIMENSIONAL fields (length the rocket spans + bore the rocket
# fits through) are sized from the rocket geometry (``preset.L_ref`` +
# ``preset.body_diameter_m``), CLAMPED to the C++ ``param_schema`` bounds (the
# single source — Rule #14, no duplicated bounds). Non-dimensional fields
# (pressures, friction, num_engines, carrier velocity, …) stay at the C++
# launcher's physics defaults (``parse_config`` applies them for missing keys).
# An explicit config (the future J-R7.21.16 form) wins per-field — the
# documented merge order. The C++ constructor validator is the safety net
# (Rule #12): a derived value outside bounds would JIHAD_ASSERT → 422; the
# schema clamp keeps every value in range, proven by
# ``test_launcher_config_autoscale.py`` (all 9 dimensional archetypes attach
# for tiny/medium/huge rockets with 0 rejections).
#
# @req SR-LAUNCH-IFACE-001 Rule #16 Rule #36

# Per-archetype dimensional mapping: ``launcher_config`` field (the EXACT C++
# ``param_schema`` key) → (rocket source, scale factor). Only DIMENSIONAL
# fields appear; everything else keeps the C++ default. The drift-guard test
# asserts every field here exists in the archetype's ``param_schema`` (Rule
# #14). Factors mirror the render-side rationale in ``launcherScale.ts``:
# ``length`` = the rocket spans/clears this dimension; ``diameter`` = the
# rocket must fit through this bore.
_LAUNCHER_DIM_MAP: Dict[str, List[Tuple[str, str, float]]] = {
    # Rail: beam spans ~95 % of the rocket (nose just clears the front shoe).
    "rail": [("rail_length_m", "length", 0.95)],
    # Tube: 5 % length clearance to slide out; bore 8 % over rocket diameter.
    "tube": [("tube_length_m", "length", 1.05), ("tube_inner_diameter_m", "diameter", 1.08)],
    "soft_tube": [("tube_length_m", "length", 1.05), ("tube_inner_diameter_m", "diameter", 1.08)],
    # Canister VLS: cell 10 % over rocket length; bore 15 % over (liner).
    "canister_vls": [
        ("canister_length_m", "length", 1.10),
        ("canister_inner_diameter_m", "diameter", 1.15),
    ],
    # Silo: rocket fully recessed (1.5×); bore much wider (cold-gas plenum).
    "silo": [("silo_depth_m", "length", 1.5), ("silo_inner_diameter_m", "diameter", 1.8)],
    # TEL: erector rail spans the rocket; bore ≈ rocket diameter (pressure area).
    "tel": [("rail_length_m", "length", 0.95), ("bore_diameter_m", "diameter", 1.0)],
    # Tower: lattice 1.6× the rocket so the service arms clear the nose.
    "tower": [("tower_height_m", "length", 1.6)],
    # Aircraft rail: SHORT rail (rocket overhangs) — only the bore tracks the
    # rocket diameter; rail_length stays at the LAU-class default.
    "aircraft_rail": [("bore_diameter_m", "diameter", 1.0)],
    # aircraft_pylon + free_body: no rocket-dimension-driven config field.
}

# Dependent fields whose value must stay ≤ another (the C++ validator enforces
# the inequality). archetype → (dependent_field, anchor_field, factor):
# dependent = anchor × factor, guaranteeing the constraint when factor < 1.
_LAUNCHER_DEPENDENT_DIM: Dict[str, Tuple[str, str, float]] = {
    # RailLauncher: rail_effective_length_m ∈ (0, rail_length_m]. The default
    # 4.85 m would violate a short rail (e.g. 0.3 m) → ALWAYS derive it from
    # the (already-clamped) rail_length so the inequality holds.
    "rail": ("rail_effective_length_m", "rail_length_m", 0.9),
}


@lru_cache(maxsize=None)
def _launcher_schema_props(launcher_id: str) -> Dict[str, Any]:
    """Return the ``properties`` block of a launcher's ``param_schema``.

    Cached because the schema is static (registered at module load). This is
    the single source of truth for the per-field [minimum, maximum] used to
    clamp the auto-sized values, so the Python derivation can never emit a
    value the C++ validator would reject (Rule #14 — bounds are not duplicated
    here). Only called for ids in ``_LAUNCHER_DIM_MAP`` (all registered), so a
    lookup miss is a programmer error and is allowed to propagate (Rule #13
    fail-loud, not swallowed). A structurally-odd schema yields ``{}`` (no
    clamp data) — the C++ constructor validator stays the backstop.
    """
    schema = m13_py.launchers.get_schema(launcher_id)
    props = schema.get("properties") if isinstance(schema, dict) else None
    return props if isinstance(props, dict) else {}


def _clamp_field_to_schema(props: Dict[str, Any], field_name: str, value: float) -> float:
    """Clamp ``value`` to the schema field's [minimum, maximum]; unbounded
    sides pass through. Missing field ⇒ value unchanged (C++ is the backstop).
    """
    spec = props.get(field_name)
    if not isinstance(spec, dict):
        return value
    lo = spec.get("minimum")
    hi = spec.get("maximum")
    if isinstance(lo, (int, float)) and value < lo:
        value = float(lo)
    if isinstance(hi, (int, float)) and value > hi:
        value = float(hi)
    return value


def _derive_launcher_config_for_rocket(
    launcher_type: str,
    rocket_len_m: float,
    rocket_diam_m: float,
) -> Dict[str, float]:
    """Size a launcher's dimensional config fields to the rocket geometry.

    Returns only the dimensional fields (the length/bore the rocket
    constrains), each clamped to the C++ ``param_schema`` bounds;
    non-dimensional fields are left for the C++ ``parse_config`` defaults.
    Returns ``{}`` for archetypes without rocket-driven dimensions
    (``free_body``, ``aircraft_pylon``) or when the geometry is
    non-finite / ≤ 0 (Rule #12 defensive — the C++ defaults then apply).
    """
    dim_map = _LAUNCHER_DIM_MAP.get(launcher_type)
    if not dim_map:
        return {}
    if not (math.isfinite(rocket_len_m) and math.isfinite(rocket_diam_m)):
        return {}
    if rocket_len_m <= 0.0 or rocket_diam_m <= 0.0:
        return {}

    props = _launcher_schema_props(launcher_type)
    out: Dict[str, float] = {}
    for field_name, source, factor in dim_map:
        base = rocket_len_m if source == "length" else rocket_diam_m
        out[field_name] = _clamp_field_to_schema(props, field_name, base * factor)

    # Dependent field (e.g. rail_effective_length_m ≤ rail_length_m): derive
    # from the already-clamped anchor so the C++ inequality always holds.
    dep = _LAUNCHER_DEPENDENT_DIM.get(launcher_type)
    if dep is not None:
        dep_field, anchor_field, dep_factor = dep
        anchor_val = out.get(anchor_field)
        if anchor_val is not None:
            out[dep_field] = _clamp_field_to_schema(props, dep_field, anchor_val * dep_factor)
    return out


def _resolve_launcher_config(
    launcher_type: str,
    explicit_cfg: Optional[Dict[str, Any]],
    rocket_len_m: float,
    rocket_diam_m: float,
) -> Dict[str, Any]:
    """Merge the rocket-derived dimensional config with any explicit operator
    config. Explicit fields win per-key (the documented J-R7.21.16 merge
    order); ``None`` values in the explicit bag do NOT override a derived value.
    """
    out: Dict[str, Any] = dict(
        _derive_launcher_config_for_rocket(launcher_type, rocket_len_m, rocket_diam_m)
    )
    if explicit_cfg:
        for key, val in explicit_cfg.items():
            if val is not None:
                out[key] = val
    return out


def _resolve_gravity_model_and_origin(
    *,
    is_ecef: bool,
    round_earth_gravity_model: Optional[str] = None,
    launch_latitude_deg,
    launch_longitude_deg,
    launch_altitude_m,
    launch_altitude_hae_m,
):
    """Rule #108 single source for the plant gravity model + WGS-84 origin.

    Returns ``(gravity_model, origin_lla)`` where ``origin_lla`` is
    ``[lat_rad, lon_rad, alt_hae_m]``. Both the plant (build_simulator) and the
    nav-filter bridge (resolve_launch_site_gravity_ned) call this so they can
    never disagree on which gravity is being flown.

    - ``ecef`` + default/WGS-84   -> J2 (round-earth, WGS-84 origin)
    - ``ecef`` + firing_frame_j2  -> recovered firing-frame J2 field
    - flat_ned + latitude authored -> Somigliana (WGS-84 latitude gravity)
    - flat_ned + no latitude       -> Constant (bit-exact 9.80665, Rule #20)
    """
    effective_round_earth_gravity_model = (
        DEFAULT_ROUND_EARTH_GRAVITY_MODEL
        if is_ecef and round_earth_gravity_model is None
        else round_earth_gravity_model
    )
    if effective_round_earth_gravity_model not in (
        None,
        "wgs84_j2",
        "firing_frame_j2",
    ):
        raise ValueError(
            "round_earth_gravity_model must be 'wgs84_j2' or "
            "'firing_frame_j2'"
        )
    if not is_ecef and effective_round_earth_gravity_model is not None:
        raise ValueError(
            "round_earth_gravity_model applies only when "
            "integration_frame='ecef'"
        )
    origin_altitude_hae_m = (
        launch_altitude_m if launch_altitude_hae_m is None else float(launch_altitude_hae_m)
    )
    origin_longitude_rad = (
        0.0 if launch_longitude_deg is None else float(launch_longitude_deg) * D2R
    )
    if is_ecef:
        if effective_round_earth_gravity_model == "firing_frame_j2":
            return (
                m13_py.eom.GravityModel.FiringFrameJ2,
                np.array(
                    [
                        launch_latitude_deg * D2R,
                        origin_longitude_rad,
                        origin_altitude_hae_m,
                    ],
                    dtype=float,
                ),
            )
        return (
            m13_py.eom.GravityModel.J2,
            np.array(
                [launch_latitude_deg * D2R, origin_longitude_rad, origin_altitude_hae_m],
                dtype=float,
            ),
        )
    if launch_latitude_deg is not None:
        return (
            m13_py.eom.GravityModel.Somigliana,
            np.array(
                [launch_latitude_deg * D2R, origin_longitude_rad, origin_altitude_hae_m],
                dtype=float,
            ),
        )
    return (m13_py.eom.GravityModel.Constant, np.zeros(3, dtype=float))


def resolve_launch_site_gravity_ned(
    *,
    is_ecef: bool,
    round_earth_gravity_model: Optional[str] = None,
    launch_latitude_deg,
    launch_longitude_deg,
    launch_altitude_m,
    launch_altitude_hae_m,
) -> np.ndarray:
    """Rule #108 bridge: the launch-site gravity vector (NED, m/s²) the plant
    flies, so the nav filters mechanize the SAME gravity instead of a hardcoded
    flat 9.80665. Evaluated once at the origin (position = 0 NED).

    Legacy/frozen path (flat_ned + no latitude) -> Constant model returns exactly
    (0, 0, 9.80665), keeping every pre-existing baseline bit-identical (Rule #20).
    """
    model, origin_lla = _resolve_gravity_model_and_origin(
        is_ecef=is_ecef,
        round_earth_gravity_model=round_earth_gravity_model,
        launch_latitude_deg=launch_latitude_deg,
        launch_longitude_deg=launch_longitude_deg,
        launch_altitude_m=launch_altitude_m,
        launch_altitude_hae_m=launch_altitude_hae_m,
    )
    earth = m13_py.eom.EarthModel(origin_lla)
    g_ned = earth.compute_gravity(np.zeros(3, dtype=float), 1.0, model)
    return np.asarray(g_ned, dtype=float)


def build_simulator(
    preset_name: str,
    dt: float = DEFAULT_SIM_DT_S,
    duration: float = 30.0,
    history_min_dt: float = 0.05,
    stop_on_ground_impact: bool = True,
    stop_on_descending_altitude_shell: bool = False,
    descending_altitude_shell_hae_m: float = 0.0,
    descending_altitude_shell_min_time_s: float = 100.0,
    # J-R7.59 — launch-site MSL altitude (m). Shifts the atmosphere query so a
    # ground launch from altitude sees the correct air density. 0.0 ⇒ bit-exact.
    launch_altitude_m: float = 0.0,
    # Datum-separated round-earth origin. None preserves legacy callers by
    # falling back to launch_altitude_m; the API resolves MSL→HAE explicitly.
    launch_altitude_hae_m: Optional[float] = None,
    # J-R7.59.6 — launch-site geodetic latitude (deg). Selects the latitude-
    # dependent ISA surface gravity used by the atmosphere. None ⇒ legacy
    # 24.5° reference (bit-exact). Page 2.2 deep-inspection latitude physics-reach finding.
    launch_latitude_deg: Optional[float] = None,
    launch_longitude_deg: Optional[float] = None,
    # ECEF collision surface (WGS84 ellipsoidal height). Used only by the
    # round-earth path; flat-NED keeps ground_altitude_m semantics unchanged.
    ground_altitude_hae_m: float = 0.0,
    # Optional route-aware collision surface. The callback receives WGS84
    # geodetic latitude/longitude in degrees and returns local terrain HAE in
    # metres. It must be deterministic and perform installed/cache-only
    # lookups; simulation ticks must never trigger network I/O. None preserves
    # the legacy constant-HAE shell exactly.
    ground_altitude_hae_provider: Optional[Callable[[float, float], float]] = None,
    # F-ENV-1 / J-R-ENV-3 — Earth-rotation apparent accelerations.
    # Coriolis is live when a launch latitude is supplied. Centrifugal is
    # guarded until a non-effective J2/J2J3J4 gravity model is selectable.
    enable_coriolis_force: bool = False,
    enable_centrifugal_force: bool = False,
    # GEODETIC_TARGET_ECEF_MASTER_PLAN §6 (Phase 3) — operator Earth-model
    # selector forwarded verbatim to build_simulator_with_aero_report. 'ecef' ⇒
    # round-earth (J2 + Coriolis + centrifugal); None/'flat_ned' ⇒ bit-exact.
    integration_frame: Optional[str] = None,
    # Explicit round-earth gravity convention. None resolves through the
    # shared firing_frame_j2 system default; wgs84_j2 remains selectable.
    round_earth_gravity_model: Optional[str] = None,
    # R7.PAGE27 — Stage 2.6 Environment surface conditions. Scale the standard
    # atmosphere table (constant ΔT hot/cold day + surface-pressure ratio) so
    # the operator's authored air reaches the 6-DOF density / speed-of-sound.
    # None ⇒ ISA identity (bit-exact). Page 2.6 deep-inspection F12 closure.
    surface_temperature_c: Optional[float] = None,
    surface_pressure_hpa: Optional[float] = None,
    # R7.PAGE27 — Stage 2.6 relative humidity (%). Humid air is lighter →
    # slightly lower density. None ⇒ dry ISA (bit-exact). Gated by the isa/
    # custom toggle at the caller (None in ISA mode).
    humidity_pct: Optional[float] = None,
    # J-ENV-MSIS — Stage 2.6 empirical-atmosphere profile selector. None ⇒
    # legacy ISA table (bit-exact). Forwarded verbatim.
    atmosphere_profile_id: Optional[str] = None,
    atmosphere_density_offset_frac: float = 0.0,
    wind_ned: np.ndarray | None = None,
    apply_high_mach_correction: bool = False,
    high_mach_cone_half_angle_deg: float = 12.0,
    # R3.8.8 — TPS ablation toggle. When False (default) the simulator
    # is built bit-exactly the way pre-R3.8.8 callers got it; when True
    # an AblationModel is attached so the simulator integrates mass
    # loss + CG shift every tick.
    enable_ablation: bool = False,
    ablation_material: str = "carbon-carbon",
    tps_thickness_mm: float = 5.0,
    nose_radius_m: float = 0.05,
    # R3.8.9 — Stabilization mode + per-mode spin parameters. Only
    # consulted when stabilization_mode == 'spin'.
    stabilization_mode: str = "fin",
    initial_spin_rate_rad_s: float = 0.0,
    spin_body_diameter_m: float = 0.127,
    spin_magnus_coefficient: float = 0.30,
    spin_rolling_damping_coefficient: float = -0.001,
    # R3.x — Variable wind profile + g-load envelope. Closing the last
    # two Rule #1 violations (wizard fields previously ignored by the
    # engine). Both default to the legacy bit-exact path so existing
    # callers are unaffected.
    wind_profile: Optional[List[Dict[str, float]]] = None,
    g_load_max: float = 0.0,
    # Structural-envelope + geofence evaluation limits (Stage 2.7).
    max_q_pa: float = 0.0,
    geofence_max_range_m: float = 0.0,
    geofence_max_altitude_m: float = 0.0,
    geofence_lateral_bound_m: float = 0.0,
    geofence_reference_heading_rad: float = 0.0,
    # Output-divergence simulation-failure policy.
    # True (default / cert) fails on any divergence;
    # False (sandbox) lets finite divergences (max_q / lateral_g) run to
    # `duration` (NaN/Inf still fails). Warning fires in both (Rule #13).
    fail_on_output_divergence: bool = True,
    # System/operator numerical policy; rocket catalogs never select it.
    integrator: str = DEFAULT_SIM_INTEGRATOR,
    # J-AER-OVR — aero override + ca_multiplier. Frame-material was
    # removed from the system on 2026-05-12 (vaporware cleanup) because
    # no simulator consumer ever read it; the CA knob below is the single
    # user-level multiplier exposed by Page 1.7.
    #   ``aero_override`` = (mach_axis, alpha_axis, ca, cn, cm) — when
    #       provided, the simulator uses this grid verbatim (Tier 1,
    #       wizard CSV upload).
    #   ``aero_override_filename`` = audit echo.
    #   ``user_ca_multiplier`` = wizard advanced-field knob (0.1 – 10.0).
    # Both default to the legacy-bit-exact path.
    aero_override: Optional[
        Tuple[List[float], List[float], List[List[float]], List[List[float]], List[List[float]]]
    ] = None,
    aero_override_filename: Optional[str] = None,
    aero_table_overrides: Optional[Mapping[str, _AeroCsvTextOverride]] = None,
    user_damping_units: Optional[str] = None,
    user_reference_diameter_m: Optional[float] = None,
    user_reference_area_m2: Optional[float] = None,
    user_ca_multiplier: float = 1.0,
    user_sideslip_angle_policy: Optional[str] = None,
    user_ca_angle_policy: Optional[str] = None,
    # J-MC.15-PHASE16-K — CN + CM multipliers (aero phase 16 Tier 1).
    # Default 1.0 ⇒ bit-exact baseline. Operator authors via RunRequest.
    # {cn,cm}_multiplier; MC perturbs via {cn_alpha,cm_q}_sigma_pct.
    user_cn_multiplier: float = 1.0,
    user_cm_multiplier: float = 1.0,
    # J-MC.AERO.TIER2.WIRE (2026-06-07) — Phase 16 K Tier-2 multipliers.
    # Defaults (1.0/0.0) keep every existing caller bit-exact (Rule #20).
    user_cy_multiplier: float = 1.0,
    user_clp_multiplier: float = 1.0,
    user_cnr_multiplier: float = 1.0,
    user_cn_delta_multiplier: float = 1.0,
    user_cm_delta_multiplier: float = 1.0,
    user_cp_shift_m: float = 0.0,
    user_magnus_multiplier: float = 1.0,
    user_base_drag_multiplier: float = 1.0,
    user_compressibility_multiplier: float = 1.0,
    user_fin_effectiveness_multiplier: float = 1.0,
    # J-R3.7.4 — Liquid/hybrid propulsion override. None ⇒ legacy solid
    # path (bit-exact). When set, the engine pre-bake replaces the
    # preset CSV thrust curve.
    propulsion_override: Optional[Any] = None,
    # J-R7.7.5.22 — Wizard-authored per-stage override (see
    # `build_simulator_with_aero_report`). None ⇒ catalog stages used.
    stages_override: Optional[List[Dict[str, Any]]] = None,
    gnc_discrete_commands: Optional[Any] = None,
    stage_mass_semantics: str = COMPONENT_STACK,
    # J-R7.21.21 — Launch-platform archetype + config (Page 2.3). None /
    # 'free_body' ⇒ no launcher (bit-exact). See the keyword docs on
    # `build_simulator_with_aero_report`. @req SR-LAUNCH-IFACE-001 Rule #16
    launcher_type: Optional[str] = None,
    launcher_config: Optional[Dict[str, Any]] = None,
    # J-EXPERT-D10.RULE92 (2026-06-05) — Rule #92 escape hatch for
    # synthetic test fixtures that pass a non-catalog `preset_name`
    # (e.g. fabricated string ids that don't correspond to a real
    # rocket folder). Production callers MUST NOT set this — the
    # CI gate `tools/check_runtime_catalog_verification.py` scans for
    # `_skip_runtime_catalog_check=True` outside the `tests/` tree.
    _skip_runtime_catalog_check: bool = False,
) -> "m13_py.sim.Simulator":
    """Build a ready-to-run Simulator for the given preset.

    Back-compat contract: returns ``Simulator`` only. Callers that need
    the accompanying ``AeroSourceReport`` + ``PropulsionSourceReport``
    (e.g. the ``/api/runs`` endpoint so it can echo ``RunResponse.aero``
    / ``RunResponse.propulsion``) should use
    :func:`build_simulator_with_aero_report` which returns all three.
    """
    sim, _aero_report, _prop_report = build_simulator_with_aero_report(
        preset_name=preset_name,
        _skip_runtime_catalog_check=_skip_runtime_catalog_check,
        dt=dt,
        duration=duration,
        history_min_dt=history_min_dt,
        stop_on_ground_impact=stop_on_ground_impact,
        stop_on_descending_altitude_shell=stop_on_descending_altitude_shell,
        descending_altitude_shell_hae_m=descending_altitude_shell_hae_m,
        descending_altitude_shell_min_time_s=descending_altitude_shell_min_time_s,
        launch_altitude_m=launch_altitude_m,
        launch_altitude_hae_m=launch_altitude_hae_m,
        launch_latitude_deg=launch_latitude_deg,
        launch_longitude_deg=launch_longitude_deg,
        ground_altitude_hae_m=ground_altitude_hae_m,
        ground_altitude_hae_provider=ground_altitude_hae_provider,
        enable_coriolis_force=enable_coriolis_force,
        enable_centrifugal_force=enable_centrifugal_force,
        integration_frame=integration_frame,
        round_earth_gravity_model=round_earth_gravity_model,
        surface_temperature_c=surface_temperature_c,
        surface_pressure_hpa=surface_pressure_hpa,
        humidity_pct=humidity_pct,
        atmosphere_profile_id=atmosphere_profile_id,
        atmosphere_density_offset_frac=atmosphere_density_offset_frac,
        wind_ned=wind_ned,
        apply_high_mach_correction=apply_high_mach_correction,
        high_mach_cone_half_angle_deg=high_mach_cone_half_angle_deg,
        enable_ablation=enable_ablation,
        ablation_material=ablation_material,
        tps_thickness_mm=tps_thickness_mm,
        nose_radius_m=nose_radius_m,
        stabilization_mode=stabilization_mode,
        initial_spin_rate_rad_s=initial_spin_rate_rad_s,
        spin_body_diameter_m=spin_body_diameter_m,
        spin_magnus_coefficient=spin_magnus_coefficient,
        spin_rolling_damping_coefficient=spin_rolling_damping_coefficient,
        wind_profile=wind_profile,
        g_load_max=g_load_max,
        max_q_pa=max_q_pa,
        geofence_max_range_m=geofence_max_range_m,
        geofence_max_altitude_m=geofence_max_altitude_m,
        geofence_lateral_bound_m=geofence_lateral_bound_m,
        geofence_reference_heading_rad=geofence_reference_heading_rad,
        fail_on_output_divergence=fail_on_output_divergence,
        integrator=integrator,
        aero_override=aero_override,
        aero_override_filename=aero_override_filename,
        aero_table_overrides=aero_table_overrides,
        user_damping_units=user_damping_units,
        user_reference_diameter_m=user_reference_diameter_m,
        user_reference_area_m2=user_reference_area_m2,
        user_ca_multiplier=user_ca_multiplier,
        user_sideslip_angle_policy=user_sideslip_angle_policy,
        user_ca_angle_policy=user_ca_angle_policy,
        user_cn_multiplier=user_cn_multiplier,  # J-MC.15-PHASE16-K
        user_cm_multiplier=user_cm_multiplier,  # J-MC.15-PHASE16-K
        # J-MC.AERO.TIER2.WIRE (2026-06-07) — Phase 16 K Tier-2.
        user_cy_multiplier=user_cy_multiplier,
        user_clp_multiplier=user_clp_multiplier,
        user_cnr_multiplier=user_cnr_multiplier,
        user_cn_delta_multiplier=user_cn_delta_multiplier,
        user_cm_delta_multiplier=user_cm_delta_multiplier,
        user_cp_shift_m=user_cp_shift_m,
        user_magnus_multiplier=user_magnus_multiplier,
        user_base_drag_multiplier=user_base_drag_multiplier,
        user_compressibility_multiplier=user_compressibility_multiplier,
        user_fin_effectiveness_multiplier=user_fin_effectiveness_multiplier,
        propulsion_override=propulsion_override,
        stages_override=stages_override,
        gnc_discrete_commands=gnc_discrete_commands,
        stage_mass_semantics=stage_mass_semantics,
        launcher_type=launcher_type,
        launcher_config=launcher_config,
    )
    return sim


def _resolve_start_in_free_flight(
    preset: RocketPreset,
    requested: bool,
) -> bool:
    """Resolve an air-drop free-flight request from propulsion capability.

    Mission labels such as ``glide`` describe what the vehicle does after
    boost; they do not prove that the vehicle has no boost.  Starting every
    air-launched glide mission in ``CoastAscent`` therefore skipped the powered
    phase of high-thrust weapons such as AGM-88.  The flight-phase manager's
    Armed→Launch transition uses a 2 g axial-acceleration threshold, so use the
    same physical boundary here: only an intrinsically unpowered glider or a
    requested drop whose peak thrust cannot cross that boundary starts in free
    flight.
    """
    if bool(getattr(preset, "is_unpowered_glide", False)):
        return True
    if not requested:
        return False

    wet_mass_kg = float(preset.mass_dry) + float(preset.mass_propellant)
    finite_thrusts = [
        float(thrust)
        for thrust in preset.thrust_profile_n
        if math.isfinite(float(thrust)) and float(thrust) > 0.0
    ]
    peak_thrust_n = max(finite_thrusts, default=0.0)
    if not math.isfinite(wet_mass_kg) or wet_mass_kg <= 0.0:
        return True
    return peak_thrust_n <= 2.0 * _G0_MS2 * wet_mass_kg


def resolve_flight_phase_schedule(
    preset_name: str,
    *,
    stages_override: Optional[List[Any]] = None,
    stage_mass_semantics: str = COMPONENT_STACK,
) -> Tuple[Tuple[float, ...], Tuple[float, ...], bool]:
    """Resolve the schedule consumed by both sim and board phase managers.

    This is a shared design-time schedule derivation seam. Flight-package
    compilation may admit only typed, qualified results with provenance; the
    board never imports the preset or derives burnout timing from a second
    approximation.
    """
    preset = get_preset(preset_name)
    if stages_override:
        stage_dicts = [
            stage.model_dump(mode="json", exclude_none=True)
            if hasattr(stage, "model_dump")
            else dict(stage)
            for stage in stages_override
        ]
        preset = _apply_stage_overrides(
            preset,
            stage_dicts,
            stage_mass_semantics=stage_mass_semantics,
        )

    burnout_times = tuple(float(stage.burn_time_s) for stage in preset.stages)
    if not burnout_times:
        burnout_times = (float(preset.burn_time_s),)
    ignition_delays = tuple(
        float(stage.ignition_delay_s)
        if stage.ignition_delay_s is not None else 0.0
        for stage in preset.stages
    )
    if not ignition_delays:
        ignition_delays = (0.0,)
    return (
        burnout_times,
        ignition_delays,
        _resolve_start_in_free_flight(preset, requested=False),
    )


def build_simulator_with_aero_report(
    preset_name: str,
    dt: float = DEFAULT_SIM_DT_S,
    duration: float = 30.0,
    history_min_dt: float = 0.05,
    stop_on_ground_impact: bool = True,
    stop_on_descending_altitude_shell: bool = False,
    descending_altitude_shell_hae_m: float = 0.0,
    descending_altitude_shell_min_time_s: float = 100.0,
    # J-R7.59 — launch-site MSL altitude (m). Shifts the atmosphere query so a
    # ground launch from altitude sees the correct air density. 0.0 ⇒ bit-exact.
    launch_altitude_m: float = 0.0,
    # WGS84 ellipsoidal height for the ECEF origin. None ⇒ legacy fallback to
    # launch_altitude_m (callers predating explicit datum separation).
    launch_altitude_hae_m: Optional[float] = None,
    # J-R7.59.6 — launch-site geodetic latitude (deg). Switches the EOM body-
    # force gravity to WGS84 Somigliana anchored at the pad (the path that
    # actually bends the trajectory) AND sets the atmosphere latitude reference
    # for consistency. None ⇒ Constant gravity + 24.5° atmosphere (bit-exact).
    # Page 2.2 deep-inspection latitude physics-reach finding (converse of launch_altitude_m
    # Finding #2 closed in J-R7.59).
    launch_latitude_deg: Optional[float] = None,
    # Longitude is dynamically irrelevant to zonal gravity but essential to an
    # honest ECEF state/geodetic inverse. None ⇒ legacy prime-meridian origin.
    launch_longitude_deg: Optional[float] = None,
    # Constant ellipsoidal collision surface used only in round-earth mode
    # when no route-aware provider is installed.
    ground_altitude_hae_m: float = 0.0,
    # Route-aware WGS84-HAE terrain surface. The C++ round-earth propagator
    # evaluates this at the vehicle's current geodetic latitude/longitude,
    # including while solving the terminal ground-crossing substep. None keeps
    # the constant-shell compatibility path bit-exact (Rule #20).
    ground_altitude_hae_provider: Optional[Callable[[float, float], float]] = None,
    # F-ENV-1 / J-R-ENV-3 — Earth-rotation apparent accelerations.
    # Coriolis is live when a launch latitude is supplied. Centrifugal is
    # guarded until a non-effective J2/J2J3J4 gravity model is selectable.
    enable_coriolis_force: bool = False,
    enable_centrifugal_force: bool = False,
    # GEODETIC_TARGET_ECEF_MASTER_PLAN §6 (Phase 3) — operator Earth-model
    # selector. 'ecef' resolves the round-earth path here: J2 gravity anchored at
    # the pad + Coriolis + centrifugal (folded into the effective flags below).
    # None / 'flat_ned' ⇒ the legacy Constant/Somigliana flat-NED path (bit-exact,
    # Rule #20). Threaded as a plain str (the schemas.IntegrationFrame Literal) so
    # this builder stays import-light; only the 'ecef' branch is new.
    integration_frame: Optional[str] = None,
    # Explicit round-earth gravity convention. None / wgs84_j2 preserves the
    # shared firing-frame default; wgs84_j2 remains selectable explicitly.
    round_earth_gravity_model: Optional[str] = None,
    reference_stage_separation_compatibility: Optional[
        Mapping[str, Any]
    ] = None,
    _reference_compatibility_authorized: bool = False,
    # R7.PAGE27 — Stage 2.6 Environment surface conditions (constant ΔT hot/
    # cold day + surface-pressure ratio applied to the atmosphere table). None
    # ⇒ ISA identity (bit-exact). Page 2.6 deep-inspection F12 closure: pre-fix
    # surface_temp_c / surface_pressure_hpa only fed the Page 2.9 solver hash,
    # never the 6-DOF density the EOM integrates (Rule #16/#31/#36).
    surface_temperature_c: Optional[float] = None,
    surface_pressure_hpa: Optional[float] = None,
    # R7.PAGE27 — Stage 2.6 relative humidity (%). Humid air is lighter (water
    # 18 g/mol < dry air 29 g/mol) → slightly lower density. None ⇒ dry ISA
    # (bit-exact). Gated by the isa/custom toggle at the caller.
    humidity_pct: Optional[float] = None,
    # J-ENV-MSIS — Stage 2.6 empirical-atmosphere profile selector. None ⇒ the
    # legacy 7-point ISA table (bit-exact, Rule #20). A profile id (e.g.
    # "midlat_avg_solaravg") reads the frozen, SHA-256-sealed climatology CSV
    # from web/public/data/atmosphere_profiles/ and feeds the SAME
    # AtmosphereModel (D3). The surface conditions above still scale it.
    atmosphere_profile_id: Optional[str] = None,
    # J-ENV-MSIS (Tier-2 MC) — uniform fractional density bias. 0.0 ⇒ bit-exact
    # (Rule #20). Applied inside AtmosphereModel::get_properties as ρ·(1+frac).
    atmosphere_density_offset_frac: float = 0.0,
    wind_ned: np.ndarray | None = None,
    apply_high_mach_correction: bool = False,
    high_mach_cone_half_angle_deg: float = 12.0,
    enable_ablation: bool = False,
    ablation_material: str = "carbon-carbon",
    tps_thickness_mm: float = 5.0,
    nose_radius_m: float = 0.05,
    stabilization_mode: str = "fin",
    # J-AIR.2.1 (G3) — request a free-flight start for an air-dropped
    # glide/cruise mission. `_resolve_start_in_free_flight` applies the actual
    # propulsion capability before this reaches FlightPhaseManager: powered
    # high-T/W weapons retain their boost, while unpowered / low-T/W drops avoid
    # stalling at Armed.
    start_in_free_flight: bool = False,
    # J-AIR.GNC.REALIZE.2 — terminal homing handoff RANGE (m). > 0 enables the
    # range-aware CoastAscent→Terminal handoff (PN engages within this slant range
    # of the target). The caller sets it ONLY for a CRUISE run (a glide keeps the
    # altitude handoff — see the FlightPhaseManager construction below). 0 ⇒
    # disabled (altitude/apogee path). @req SR-AER-AIR-LAUNCH-001
    terminal_homing_range_m: float = 0.0,
    initial_spin_rate_rad_s: float = 0.0,
    spin_body_diameter_m: float = 0.127,
    spin_magnus_coefficient: float = 0.30,
    spin_rolling_damping_coefficient: float = -0.001,
    wind_profile: Optional[List[Dict[str, float]]] = None,
    g_load_max: float = 0.0,
    # Structural-envelope (max-Q) + geofence evaluation limits from Stage 2.7.
    # Each ``<= 0`` disables that limit. geofence_reference_heading_rad resolves cross-track for
    # the lateral bound (set from the run's launch heading). @req SR-CONS-ENVELOPE-001
    max_q_pa: float = 0.0,
    geofence_max_range_m: float = 0.0,
    geofence_max_altitude_m: float = 0.0,
    geofence_lateral_bound_m: float = 0.0,
    geofence_reference_heading_rad: float = 0.0,
    # Output-divergence simulation-failure policy.
    # True (default / cert) fails on any divergence;
    # False (sandbox) lets finite divergences (max_q / lateral_g) run to
    # `duration` so the operator sees the full limit-cycle / departure in
    # the GNC Live-Lab (NaN/Inf still fails — cannot integrate past NaN).
    # The red output-divergence warning fires in both modes (Rule #13).
    # @req SR-CONS-ENVELOPE-001 Rule #13 Rule #15 Rule #20
    fail_on_output_divergence: bool = True,
    # J-SIM-INTEGRATOR-FIXED-EULER (2026-06-03) — Page 4.1 integrator
    # selector. Accepts the wire-level string ("rk4" / "rk45" /
    # "fixed-euler"); the helper translates to the C++ IntegratorKind enum
    # below. The system default is shared with RunRequest; explicit callers
    # may still select another supported integrator.
    integrator: str = DEFAULT_SIM_INTEGRATOR,
    # Internal reference-qualification seam. It is deliberately absent from
    # RunRequest/UI/catalog and keeps the outer simulator cadence unchanged.
    rk4_continuous_substeps: int = 1,
    aero_override: Optional[
        Tuple[List[float], List[float], List[List[float]], List[List[float]], List[List[float]]]
    ] = None,
    aero_override_filename: Optional[str] = None,
    aero_table_overrides: Optional[Mapping[str, _AeroCsvTextOverride]] = None,
    user_damping_units: Optional[str] = None,
    user_reference_diameter_m: Optional[float] = None,
    user_reference_area_m2: Optional[float] = None,
    user_ca_multiplier: float = 1.0,
    user_sideslip_angle_policy: Optional[str] = None,
    user_ca_angle_policy: Optional[str] = None,
    # J-MC.15-PHASE16-K — CN + CM multipliers, default 1.0 ⇒ baseline.
    user_cn_multiplier: float = 1.0,
    user_cm_multiplier: float = 1.0,
    # J-MC.AERO.TIER2.WIRE (2026-06-07) — Phase 16 K Tier-2 multipliers.
    # 10 new MC dispersion dimensions reach AerodynamicsConfig via _make_aero
    # → _aero_from_grid/_synthetic_aero → AerodynamicsModel constructor.
    # Defaults (1.0/0.0) keep every existing caller bit-exact (Rule #20).
    # @req Rule #16 — pre-fix dispersions reached RunRequest but stopped here.
    user_cy_multiplier: float = 1.0,
    user_clp_multiplier: float = 1.0,
    user_cnr_multiplier: float = 1.0,
    user_cn_delta_multiplier: float = 1.0,
    user_cm_delta_multiplier: float = 1.0,
    user_cp_shift_m: float = 0.0,
    user_magnus_multiplier: float = 1.0,
    user_base_drag_multiplier: float = 1.0,
    user_compressibility_multiplier: float = 1.0,
    user_fin_effectiveness_multiplier: float = 1.0,
    # J-R3.7.4 — Liquid/hybrid propulsion override.
    propulsion_override: Optional[Any] = None,
    # J-R7.7.5.22 — Wizard-authored per-stage override. List of dicts
    # matching `schemas.StageOverrideSpec.model_dump()`. None ⇒ catalog
    # `preset.stages` used verbatim (bit-exact with pre-J-R7.7.5.22).
    # @req SR-DSN-MULTISTAGE-WIRE-002
    stages_override: Optional[List[Dict[str, Any]]] = None,
    # GNC-owned logical stage-boundary authority. Applied after physical
    # Vehicle overrides so catalog-baseline and edited vehicles share one path.
    gnc_discrete_commands: Optional[Any] = None,
    # Explicit interpretation of stage records. Never inferred from count.
    stage_mass_semantics: str = COMPONENT_STACK,
    # Rule #16 — Wizard geometry override (Page 1.2 Frame). Dict with
    # `length_m`, `diameter_m`, `wall_thickness_mm`. None ⇒ catalog
    # preset geometry used (bit-exact legacy). @req SR-DSN-GEOMETRY-WIRE-001
    geometry_override: Optional[Dict[str, float]] = None,
    # WING_LIFTING_SURFACE_MODELING_PLAN.md — wizard-authored wing (Page 1.2).
    # Dict mirroring jihad::design::WingSetGeom (count, root_chord_m,
    # tip_chord_m, span_m, sweep_deg, position_from_nose_m, incidence_deg).
    # None ⇒ inherit the catalog wing. ``{"remove": True}`` ⇒ explicitly
    # remove it. Geometry replaces it. Keeping deletion as a typed tombstone
    # prevents null from carrying two contradictory meanings.
    # @req SR-DSN-WING-WIRE-001
    wing_override: Optional[Dict[str, Any]] = None,
    # Rule #16 — Wizard mass override (Page 1.6, single-stage). Dict with
    # `wet: {mass_kg, cg_x_m, inertia_kgm2}` + `dry: {...}`. None ⇒
    # catalog preset mass used (bit-exact legacy). @req SR-DSN-MASS-WIRE-001
    mass_override: Optional[Dict[str, Any]] = None,
    # J-ACT-MODEL — Simulation fin-servo model. Accepts either the ordinary
    # first-order RunRequest override or the FRG-only second-order-delay
    # profile resolved by app.py. None ⇒ generic default dynamics (bit-exact).
    # @req SR-DSN-ACTUATOR-MODEL-WIRE-001 Rule #16
    actuator_override: Optional[Dict[str, Any]] = None,
    # J-R7.21.21 — Launch-platform archetype (Page 2.3 LauncherTypePicker).
    # When set to a non-'free_body' id, an ILauncherModel is built from the
    # registry and attached so the early flight phase is CONSTRAINED (rail
    # 1-DOF + tip-off, tube chamber-pressure pulse, tower hold-down, silo
    # cold-launch, ...) instead of going straight to free 6-DOF. This closes
    # the F12 runtime-reach gap (MOCK_DEBT ``launcher-model-missing-port``):
    # the operator's archetype pick on Page 2.3 finally reaches the sim.
    # None / 'free_body' ⇒ no launcher (bit-exact free-6-DOF-from-t0).
    # ``launcher_config`` is the per-archetype param bag (empty ⇒ archetype
    # defaults). @req SR-LAUNCH-IFACE-001 SR-LAUNCH-LIFECYCLE-001 Rule #16
    launcher_type: Optional[str] = None,
    launcher_config: Optional[Dict[str, Any]] = None,
    # J-EXPERT-D10.RULE92 (2026-06-05) — Rule #92 escape hatch (see
    # `build_simulator` docstring above). Production callers MUST NOT
    # set this; CI gate enforces it stays inside `tests/` tree.
    _skip_runtime_catalog_check: bool = False,
    # Signed runs materialize their sign-time archive under this root.
    # When present, every preset/aero path below resolves from those sealed
    # bytes and the live catalog/cache is never consulted.
    catalog_root_override: Optional[Path] = None,
) -> Tuple["m13_py.sim.Simulator", AeroSourceReport, PropulsionSourceReport]:
    """Like :func:`build_simulator` but also returns the ``AeroSourceReport``
    + ``PropulsionSourceReport`` so ``/api/runs`` can surface them to the
    wizard.

    @req SR-AER-OVR-001 SR-PROP-WIRE-001 SR-PROP-WIRE-002
    @req SR-DSN-MULTISTAGE-WIRE-002
    """
    # ── J-EXPERT-D10.RULE92 (2026-06-05) — Rule #92 Runtime Catalog
    # Integrity. F-EXPERT-D10 closure. Pre-fix the catalog integrity
    # check (Rule #68) only fired at sign/lock paths (`vehicles.sign`,
    # `missions.lock`, `_provenance.build_catalog_snapshot`). The
    # `POST /api/runs` sandbox iteration path read `aero_coeffs.csv` +
    # `thrust_curve.csv` directly from `web/public/data/rocket_models/
    # <preset>/` with NO integrity check, so a tampered catalog
    # (attacker, mis-edit, supply-chain compromise between CI and
    # runtime) silently fed wrong physics to every sandbox run until
    # the operator finally pressed Sign hours/days later.
    #
    # The check is mtime-cached (`catalog_integrity.ensure_verified_
    # for_run`) so the hot path pays O(1) once the first run for a
    # given preset has validated the rocket folder. The slow path
    # (first call / mtime moved) re-hashes the folder + compares
    # against `catalog_manifest.json` — same code path as Rule #68.
    # A drift raises `CatalogTamperedError` which `app.py::run_sim`
    # translates to HTTP 503 with `rule: "Rule #92"` + remediation
    # pointing to `tools/check_catalog_integrity.py`.
    #
    # Synthetic preset names (the test harness sometimes builds
    # simulators from string ids that don't correspond to a real
    # catalog folder) raise `CatalogTamperedError` from the
    # downstream `verify_rocket_integrity` "rocket not on disk"
    # branch — the test fixtures opt out via
    # `JIHAD_CATALOG_RUNTIME_BYPASS=1` env or by passing
    # `_skip_runtime_catalog_check=True` (the dedicated escape hatch).
    if catalog_root_override is None and not _skip_runtime_catalog_check:
        # A legacy preset alias (single_stage_tactical → Qabthah1,
        # boost_glide → rocket_canard_warhead_ZO_n) has NO
        # `rocket_models/<alias>/` folder of its own — only a registry entry
        # built from its target's on-disk YAML. Verifying the RAW alias name
        # raised FileNotFoundError ("rocket '<alias>' not found at …") → the
        # `app.py` translates that to HTTP 404, even though `get_preset()`
        # resolves the alias fine AND `/api/health` advertises it as a valid
        # preset (and the wizard / GcsLiveView / TunerStudioView default to
        # it). Resolve the alias to its canonical fleet id so an aliased
        # preset is integrity-checked against the TARGET folder and is
        # runnable like any other. (J-PRESET-ALIAS-RUNTIME-REACH)
        _integrity_id = _PRESET_ALIASES.get(preset_name, preset_name)
        catalog_integrity.ensure_verified_for_run(_integrity_id)

    if catalog_root_override is None:
        _run_catalog = _rockets_mod._catalog()
        preset = get_preset(preset_name)
    else:
        _run_catalog = _rockets_mod._discover_catalog(
            Path(catalog_root_override)
        )
        canonical_name = canonical_catalog_id(preset_name)
        entry = _run_catalog.get(canonical_name)
        if entry is None:
            raise KeyError(
                f"signed catalog archive lacks preset {canonical_name!r}"
            )
        base = _build_preset_from_entry(canonical_name, entry)
        preset = (
            base
            if canonical_name == preset_name
            else dataclasses.replace(
                base,
                name=preset_name,
                description=(
                    base.description + f" (alias of {canonical_name})"
                ),
            )
        )
    _reference_stage_separation: Optional[Dict[str, Any]] = None
    if reference_stage_separation_compatibility is not None:
        if not _reference_compatibility_authorized:
            raise ValueError(
                "reference stage-separation compatibility requires internal "
                "reference authorization"
            )
        required_keys = {
            "pulse_start_s",
            "pulse_duration_s",
            "pulse_force_body_n",
            "post_separation_stage_index",
            "post_separation_reference_area_m2",
        }
        actual_keys = set(reference_stage_separation_compatibility)
        if actual_keys != required_keys:
            raise ValueError(
                "reference stage-separation compatibility keys must be exactly "
                f"{sorted(required_keys)}; got {sorted(actual_keys)}"
            )
        pulse_start_s = float(
            reference_stage_separation_compatibility["pulse_start_s"]
        )
        pulse_duration_s = float(
            reference_stage_separation_compatibility["pulse_duration_s"]
        )
        force_raw = reference_stage_separation_compatibility[
            "pulse_force_body_n"
        ]
        if (
            not isinstance(force_raw, (list, tuple))
            or len(force_raw) != 3
        ):
            raise ValueError(
                "reference separation pulse force must contain three body axes"
            )
        pulse_force_body_n = tuple(float(value) for value in force_raw)
        stage_index_raw = reference_stage_separation_compatibility[
            "post_separation_stage_index"
        ]
        if isinstance(stage_index_raw, bool) or not isinstance(stage_index_raw, int):
            raise ValueError(
                "post-separation stage index must be an integer"
            )
        stage_index = int(stage_index_raw)
        reference_area_m2 = float(
            reference_stage_separation_compatibility[
                "post_separation_reference_area_m2"
            ]
        )
        if (
            not math.isfinite(pulse_start_s)
            or pulse_start_s < 0.0
            or not math.isfinite(pulse_duration_s)
            or not (0.0 < pulse_duration_s <= 1.0)
            or not all(math.isfinite(value) for value in pulse_force_body_n)
            or not any(value != 0.0 for value in pulse_force_body_n)
            or max(abs(value) for value in pulse_force_body_n) > 1.0e6
            or stage_index < 1
            or stage_index >= len(preset.stages)
            or not math.isfinite(reference_area_m2)
            or not (0.0 < reference_area_m2 <= 100.0)
        ):
            raise ValueError(
                "reference stage-separation compatibility is outside its "
                "finite bounded envelope"
            )
        _reference_stage_separation = {
            "pulse_start_s": pulse_start_s,
            "pulse_duration_s": pulse_duration_s,
            "pulse_force_body_n": pulse_force_body_n,
            "post_separation_stage_index": stage_index,
            "post_separation_reference_area_m2": reference_area_m2,
        }
    # Rule #113 direct-helper guard. REST callers are already protected by
    # RunRequest's paired-field validator, but tests/tools can call this
    # factory directly. A damping deck without its rate basis is physically
    # ambiguous; a basis without a replacement deck must not silently mutate
    # catalog interpretation.
    _has_damping_override = bool(
        aero_table_overrides and "damping_coeffs" in aero_table_overrides
    )
    if _has_damping_override != (user_damping_units is not None):
        raise ValueError(
            "user_damping_units and aero_table_overrides['damping_coeffs'] "
            "must be supplied together"
        )
    # F-ENV-1 / J-R-ENV-3 / GEODETIC_TARGET_ECEF §6 — native-call guard +
    # Earth-model resolution. app.py emits structured HTTP 422 for REST/WS
    # callers; this is the direct-helper equivalent (Rule #32 native-caller
    # defense) so tests/tools cannot accidentally build a silent equator-frame
    # Coriolis run or double-count centrifugal acceleration.
    #
    # integration_frame='ecef' is the authoritative round-earth selector: it
    # FOLDS Coriolis + centrifugal on (regardless of the bare flags, so a direct
    # caller that passes only integration_frame='ecef' still gets the physics)
    # and below switches gravity to J2. Because J2 is a non-effective gravity
    # model, the folded centrifugal is safe (no double-count).
    _is_ecef = integration_frame == "ecef"
    _use_coriolis = bool(enable_coriolis_force) or _is_ecef
    _use_centrifugal = bool(enable_centrifugal_force) or _is_ecef
    if _use_coriolis and launch_latitude_deg is None:
        raise ValueError(
            "Earth-rotation physics (enable_coriolis_force, or "
            "integration_frame='ecef') requires launch_latitude_deg; refusing "
            "to assume an equator NED frame"
        )
    # Standalone centrifugal on the effective Constant/Somigliana gravity models
    # would double-count; only the 'ecef' (J2) path may turn it on.
    if bool(enable_centrifugal_force) and not _is_ecef:
        raise ValueError(
            "standalone enable_centrifugal_force requires a non-effective "
            "J2/J2J3J4 gravity model (integration_frame='ecef'); "
            "Constant/Somigliana would double-count it"
        )
    # J-R7.7.5.22 — Apply wizard-authored stage overrides (if any) before
    # the rest of the pipeline reads `preset.stages`. The override
    # rebuilds `preset` end-to-end with operator-authored masses /
    # thrust / separation, so `_mass_properties`, `_build_propulsion`,
    # and `FlightPhaseManager` below see the wizard's choices.
    # None / empty ⇒ no-op (catalog stages used verbatim).
    if stages_override:
        preset = _apply_stage_overrides(
            preset,
            stages_override,
            stage_mass_semantics=stage_mass_semantics,
        )
    if gnc_discrete_commands is not None:
        preset = _apply_gnc_discrete_commands(
            preset,
            gnc_discrete_commands,
        )
    # Rule #16 / Rule #117 — Apply wizard-authored PHYSICAL frame geometry
    # (Page 1.2) without destroying an independently-authored aerodynamic
    # coefficient reference.  A stage whose Sref/Dref followed its old physical
    # diameter remains coupled when the body diameter is edited.  A stage such
    # as Raj's separated warhead (physical D=0.397 m, coefficient Dref=0.1 m,
    # Sref=0.1 m²) remains deliberately independent.
    if geometry_override:
        _go_len = float(geometry_override.get("length_m", preset.L_ref))
        _go_dia = float(geometry_override.get("diameter_m", preset.D_body))
        _go_wall = float(geometry_override.get("wall_thickness_mm", 0.0)) * 1e-3
        _go_sref = math.pi * (_go_dia / 2.0) ** 2
        _catalog_ui_default_wall_m = 0.002
        if (
            preset.wall_thickness_m <= 0.0
            and math.isclose(_go_len, preset.L_ref, rel_tol=0.0, abs_tol=1e-12)
            and math.isclose(_go_dia, preset.D_body, rel_tol=0.0, abs_tol=1e-12)
            and math.isclose(
                _go_wall,
                _catalog_ui_default_wall_m,
                rel_tol=0.0,
                abs_tol=1e-12,
            )
        ):
            # Catalog projection represents an absent wall with the editable
            # UI's 2 mm seed.  Sending that untouched seed back from a fork is
            # not authorship and must not silently attach a structural model.
            _go_wall = preset.wall_thickness_m

        _geometry_is_noop = (
            math.isclose(_go_len, preset.L_ref, rel_tol=0.0, abs_tol=1e-12)
            and math.isclose(_go_dia, preset.D_body, rel_tol=0.0, abs_tol=1e-12)
            and math.isclose(
                _go_wall,
                preset.wall_thickness_m,
                rel_tol=0.0,
                abs_tol=1e-12,
            )
        )
        if not _geometry_is_noop:
            _length_changed = not math.isclose(
                _go_len, preset.L_ref, rel_tol=0.0, abs_tol=1e-12
            )
            _diameter_changed = not math.isclose(
                _go_dia, preset.D_body, rel_tol=0.0, abs_tol=1e-12
            )
            _wall_changed = not math.isclose(
                _go_wall,
                preset.wall_thickness_m,
                rel_tol=0.0,
                abs_tol=1e-12,
            )

            def _stage_with_physical_geometry(
                stage: StagePreset, stage_index: int
            ) -> StagePreset:
                old_body_dia = float(stage.body_diameter_m or preset.D_body)
                old_ref_area = stage.reference_area_m2
                old_ref_dia = stage.reference_diameter_m
                old_circle_area = math.pi * (old_body_dia / 2.0) ** 2
                area_was_body_coupled = old_ref_area is None or math.isclose(
                    float(old_ref_area),
                    old_circle_area,
                    rel_tol=1e-9,
                    abs_tol=1e-12,
                )
                diameter_was_body_coupled = old_ref_dia is None or math.isclose(
                    float(old_ref_dia),
                    old_body_dia,
                    rel_tol=1e-9,
                    abs_tol=1e-12,
                )
                return dataclasses.replace(
                    stage,
                    reference_area_m2=(
                        _go_sref
                        if _diameter_changed and area_was_body_coupled
                        else old_ref_area
                    ),
                    reference_diameter_m=(
                        _go_dia
                        if _diameter_changed and diameter_was_body_coupled
                        else old_ref_dia
                    ),
                    body_diameter_m=(
                        _go_dia if _diameter_changed else stage.body_diameter_m
                    ),
                    wall_thickness_m=(
                        _go_wall
                        if _wall_changed and stage_index == 0
                        else stage.wall_thickness_m
                    ),
                    length_m=(
                        _go_len
                        if _length_changed and len(preset.stages) == 1
                        else stage.length_m
                    ),
                )

            preset = dataclasses.replace(
                preset,
                L_ref=_go_len if _length_changed else preset.L_ref,
                D_body=_go_dia if _diameter_changed else preset.D_body,
                S_ref=_go_sref if _diameter_changed else preset.S_ref,
                body_diameter_m=(
                    _go_dia if _diameter_changed else preset.body_diameter_m
                ),
                wall_thickness_m=(
                    _go_wall if _wall_changed else preset.wall_thickness_m
                ),
                stages=[
                    _stage_with_physical_geometry(stage, idx)
                    for idx, stage in enumerate(preset.stages)
                ],
            )

    # Rocket-level aerodynamic reference authoring is intentionally applied
    # after physical geometry. It may change the coefficient moment/damping
    # scale, but never body diameter, structural geometry, or rendering.
    # Per-stage values remain the more-specific authority.
    preset = _apply_aero_reference_diameter_override(
        preset,
        user_reference_diameter_m,
        stages_override,
    )
    preset = _apply_aero_reference_area_override(
        preset,
        user_reference_area_m2,
        stages_override,
    )

    # The root aero model is the active stage-zero model. A stage-zero policy
    # therefore outranks the rocket-level fallback even on a single-stage run;
    # later stages are resolved independently in the swap loops below.
    _effective_root_ca_angle_policy = user_ca_angle_policy
    if stages_override:
        stage_zero_ca_policy = stages_override[0].get("ca_angle_policy")
        if stage_zero_ca_policy is not None:
            _effective_root_ca_angle_policy = str(stage_zero_ca_policy)

    # WING_LIFTING_SURFACE_MODELING_PLAN.md — wizard-authored wing replaces the
    # preset's wing_set so the operator's lifting surface reaches the aero grid
    # (Rule #16). The explicit removal tombstone clears the wing; None alone
    # inherits the catalog wing. The CN/CA injection happens downstream in
    # _make_aero via _wing_geom_from_dict.
    if wing_override is not None:
        _wo = wing_override or {}
        if _wo.get("remove") is True:
            preset = dataclasses.replace(preset, wing_set=None)
        else:
            _wo_valid = bool(
                _wo.get("count", 0)
                and _wo.get("root_chord_m", 0.0)
                and _wo.get("span_m", 0.0)
            )
            if not _wo_valid:
                raise ValueError(
                    "wing_override geometry is incomplete; use "
                    "{'remove': true} to remove the catalog wing"
                )
            preset = dataclasses.replace(preset, wing_set=dict(_wo))
    # Rule #16 — Apply wizard-authored rocket-level mass (Page 1.6,
    # single-stage). Replaces the catalog preset's mass/CG/inertia
    # scalars so the trajectory uses the operator's authored values.
    #
    # Rule #15 + Rule #16 F12 closure (2026-05-25, J-R7.34.MASS):
    #
    # The original implementation only updated the rocket-level scalars
    # (``preset.mass_dry``, ``mass_propellant``, ``xcg_*``, ``inertia_*``)
    # via ``dataclasses.replace``. The single-stage ``preset.stages[0]``
    # — populated at preset construction time by
    # ``_build_preset_from_entry`` — was NEVER touched because
    # ``dataclasses.replace`` carries shared references through unchanged
    # fields. ``_mass_properties`` (the function that feeds the C++
    # ``MassPropertiesModel``) reads ONLY from ``preset.stages[*]``, so
    # the wizard's mass authoring was silently dropped for single-stage
    # rockets while ``_build_propulsion`` (which reads
    # ``preset.mass_propellant`` directly) consumed it — producing
    # physically inconsistent runs (rocket starts at catalog mass,
    # burns override propellant → negative residual structural mass).
    #
    # The fix mirrors the multi-stage path (``_apply_stage_overrides``):
    # rebuild ``stages[0]`` from the same override values so both
    # consumers (propulsion + mass-properties) see identical inputs.
    # The wizard's contract for the wire is to send ``mass_override``
    # only for ``stages.length < 2`` (``useSimStore.ts:1801-1815``).
    #
    # F-STAGE-1 / J-R-MASS-1 (2026-06-02) — Rule #16 + Rule #41 closure:
    #
    # Pre-J-R-MASS-1 the apply ran UNCONDITIONALLY on every present
    # ``mass_override``. On a MULTI-stage preset (either built by
    # ``_apply_stage_overrides`` above or a multi-stage catalog clone),
    # ``_sync_single_stage_mass`` rewrote ONLY ``stages[0]`` and left
    # ``stages[1..N]`` untouched — a silent partial application that
    # destroyed the operator's authored stage 0 mass without any signal.
    # The wizard's one-sided gate above stopped wizard runs from
    # tripping it, but direct API callers + regression tests bypassed it.
    #
    # The new policy (documented in
    # ``_warnings.collect_mass_override_multistage_warnings``):
    # per-stage ``stages_override[].mass_properties`` is the SINGLE
    # SOURCE OF TRUTH for multi-stage runs. Rocket-level mass_override
    # is for single-stage drafts only. When the resolved preset has
    # ≥ 2 stages the apply is SKIPPED and a structured warning is
    # emitted at the endpoint layer so the caller knows the rocket-
    # level value was ignored — no more silent partial application.
    #
    # @req SR-DSN-MASS-WIRE-001 Rule #16 F12 + Rule #41 (F-STAGE-1 / J-R-MASS-1) closure
    # J-MC.15-PHASE17-LN (2026-06-07) — capture optional CG y/z offsets
    # from the mass_override payload. Applied to the MassPropertiesModel
    # AFTER the simulator is built (via `mass_model_->shift_cg(0, dy, dz)`)
    # because the scalar CG path above only knows about cg_x. Default to
    # 0.0 ⇒ no lateral/vertical offset ⇒ bit-exact pre-J-MC.15-PHASE17-LN
    # baseline (Rule #20). Lazily-captured here so the per-tick MC
    # dispersion (`cg_offset_lateral_sigma_m` + `cg_offset_vertical_
    # sigma_m`) reaches the C++ MassPropertiesModel exactly once via the
    # shift_cg ABI. The shift is signed (positive +Y = body right,
    # positive +Z = body down per NED-body convention).
    _cg_y_offset_m = 0.0
    _cg_z_offset_m = 0.0
    if mass_override:
        _wet_y_z = mass_override.get("wet", {}) if isinstance(mass_override, dict) else {}
        if _wet_y_z:
            # Take the wet anchor's offset (the in-flight mass anchor — the
            # dry anchor's y/z are typically identical for a coherent build).
            _cg_y_offset_m = float(_wet_y_z.get("cg_y_m", 0.0) or 0.0)
            _cg_z_offset_m = float(_wet_y_z.get("cg_z_m", 0.0) or 0.0)
    if mass_override and len(preset.stages) < 2:
        _wet = mass_override.get("wet", {})
        _dry = mass_override.get("dry", {})
        _mass_wet = float(_wet.get("mass_kg", preset.mass_dry + preset.mass_propellant))
        _mass_dry = float(_dry.get("mass_kg", preset.mass_dry))
        _cg_wet = float(_wet.get("cg_x_m", preset.xcg_full))
        _cg_dry = float(_dry.get("cg_x_m", preset.xcg_dry))
        _inertia_wet = tuple(float(x) for x in _wet.get("inertia_kgm2", preset.inertia_full))
        _inertia_dry = tuple(float(x) for x in _dry.get("inertia_kgm2", preset.inertia_dry))
        _mass_prop = max(0.0, _mass_wet - _mass_dry)
        preset = dataclasses.replace(
            preset,
            mass_dry=_mass_dry,
            mass_propellant=_mass_prop,
            xcg_dry=_cg_dry,
            xcg_full=_cg_wet,
            inertia_dry=_inertia_dry,
            inertia_full=_inertia_wet,
            stages=_sync_single_stage_mass(
                preset.stages,
                mass_dry=_mass_dry,
                mass_propellant=_mass_prop,
                xcg_dry=_cg_dry,
                xcg_full=_cg_wet,
                inertia_dry=_inertia_dry,
                inertia_full=_inertia_wet,
            ),
        )
    # Rule #113 — a user-authored damping table carries its unit basis as
    # an inseparable semantic pair. The RunRequest validator guarantees the
    # value appears iff the stage-0 damping override appears. Keep later
    # stages on their own catalog declarations; the current secondary-table
    # override contract is explicitly stage 0 only.
    if user_damping_units is not None:
        _damping_units_enum(user_damping_units)  # fail loud for direct callers
        preset = dataclasses.replace(preset, damping_units=user_damping_units)
    cfg = m13_py.sim.SimConfig()
    cfg.dt = dt
    cfg.duration = duration
    cfg.history_min_dt = history_min_dt
    cfg.stop_on_ground_impact = stop_on_ground_impact
    cfg.stop_on_descending_altitude_shell = bool(
        stop_on_descending_altitude_shell
    )
    cfg.descending_altitude_shell_hae_m = float(
        descending_altitude_shell_hae_m
    )
    cfg.descending_altitude_shell_min_time_s = float(
        descending_altitude_shell_min_time_s
    )
    # Internal reference-authoring compatibility is an execution-lane
    # authorization, not a stage-separation side effect.  Preserve it on the
    # SimConfig even when the reference has no historical separation pulse so
    # launcher recovery can consume authoring-only compatibility inputs.  The
    # parameter is private and defaults false, therefore ordinary and
    # Monte-Carlo runs cannot acquire this lane from request/catalog data.
    cfg.reference_compatibility_authorized = bool(
        _reference_compatibility_authorized
    )
    cfg.launch_altitude_m = launch_altitude_m  # J-R7.59 — atmosphere MSL offset
    separation_devices = []
    for stage_index, stage in enumerate(preset.stages[:-1]):
        raw_device = stage.separation_device
        if not isinstance(raw_device, dict) or not raw_device.get("enabled", True):
            continue
        device = m13_py.sim.SeparationDeviceConfig()
        device.stage_index = stage_index
        device.thruster_count = int(raw_device["thruster_count"])
        device.force_per_thruster_n = float(raw_device["force_per_thruster_n"])
        device.duration_s = float(raw_device["duration_s"])
        device.axial_cant_deg = float(raw_device.get("axial_cant_deg", 0.0))
        device.ring_station_from_nose_m = float(
            raw_device["ring_station_from_nose_m"]
        )
        device.ring_radius_m = float(raw_device["ring_radius_m"])
        device.clocking_offset_deg = float(
            raw_device.get("clocking_offset_deg", 0.0)
        )
        separation_devices.append(device)
    cfg.separation_devices = separation_devices
    # Signed historical artifacts may still carry the former flattened pulse.
    # It is a fallback only: once the catalog/draft authors a complete device,
    # applying both would double the separation force.
    has_authored_separation_device = any(
        isinstance(stage.separation_device, dict)
        and stage.separation_device.get("enabled", True)
        for stage in preset.stages[:-1]
    )
    if (
        _reference_stage_separation is not None
        and not has_authored_separation_device
    ):
        cfg.reference_separation_pulse_enabled = True
        cfg.reference_separation_pulse_start_s = _reference_stage_separation[
            "pulse_start_s"
        ]
        cfg.reference_separation_pulse_duration_s = _reference_stage_separation[
            "pulse_duration_s"
        ]
        cfg.reference_separation_pulse_force_body_n = np.asarray(
            _reference_stage_separation["pulse_force_body_n"],
            dtype=float,
        )
    cfg.ground_altitude_hae_m = float(ground_altitude_hae_m)
    if ground_altitude_hae_provider is not None:
        cfg.ground_altitude_hae_provider = ground_altitude_hae_provider
    cfg.nose_radius_m = nose_radius_m  # R3.8.8 — Sutton-Graves geometry
    cfg.initial_spin_rate_rad_s = initial_spin_rate_rad_s  # R3.8.9
    cfg.g_load_max = float(g_load_max)  # R3.x — envelope evaluation
    # Stage 2.7 structural-envelope + geofence evaluation limits.
    # @req SR-CONS-ENVELOPE-001
    cfg.max_q_pa = float(max_q_pa)
    cfg.geofence_max_range_m = float(geofence_max_range_m)
    cfg.geofence_max_altitude_m = float(geofence_max_altitude_m)
    cfg.geofence_lateral_bound_m = float(geofence_lateral_bound_m)
    cfg.geofence_reference_heading_rad = float(geofence_reference_heading_rad)
    # Output-divergence simulation-failure policy. True: any output divergence
    # fails. False (sandbox): finite divergences (max_q / lateral_g) run
    # to `duration` so the operator watches the limit-cycle / departure
    # unfold in the Live-Lab charts; a non-finite state (NaN/Inf) still
    # fails regardless (cannot integrate past NaN). The red output-
    # divergence warning fires in BOTH modes (Rule #13).
    cfg.fail_on_output_divergence = bool(fail_on_output_divergence)
    # J-SIM-INTEGRATOR-FIXED-EULER (2026-06-03) + J-SIM-INTEGRATOR-RK45
    # (2026-06-28) — translate the wire string to the C++ IntegratorKind
    # enum. The shared system default resolves to RK4.
    # Unsupported values (dop853) never reach this helper — `app.py`
    # rejects them with HTTP 422 upstream. The else-branch is a
    # defensive fail-loud per Rule #13 in case a native caller bypasses
    # the endpoint gate.
    if integrator == "rk4":
        cfg.integrator_kind = m13_py.sim.IntegratorKind.Rk4
    elif integrator == "fixed-euler":
        cfg.integrator_kind = m13_py.sim.IntegratorKind.FixedEuler
    elif integrator == "rk45":
        cfg.integrator_kind = m13_py.sim.IntegratorKind.Rk45
    else:
        raise ValueError(
            f"build_simulator: integrator={integrator!r} is not wired into "
            "the C++ IntegratorKind enum. Supported values are 'rk4', "
            "'fixed-euler' and 'rk45'; dop853 "
            "requires its own session "
            "(MOCK_DEBT::simulator-integrator-dop853-pending)."
        )
    # J-SIM-INTEGRATOR-FIXED-EULER (2026-06-03) + J-SIM-INTEGRATOR-RK45
    # (2026-06-28) — wire-level string → C++ IntegratorKind enum. Default
    # "rk4" preserves Rule #20 bit-exact. dop853 is STILL gated by the
    # endpoint (its wire session has not landed); the gate prevents callers
    # from reaching this branch with that string, but the factory still
    # guards defensively.
    _integrator_map = {
        "rk4": m13_py.sim.IntegratorKind.Rk4,
        "fixed-euler": m13_py.sim.IntegratorKind.FixedEuler,
        "rk45": m13_py.sim.IntegratorKind.Rk45,
    }
    if integrator not in _integrator_map:
        raise ValueError(
            f"build_simulator_with_aero_report: unsupported integrator "
            f"{integrator!r}. Expected one of {sorted(_integrator_map)}."
        )
    cfg.integrator_kind = _integrator_map[integrator]
    cfg.rk4_continuous_substeps = int(rk4_continuous_substeps)
    if wind_ned is not None:
        cfg.wind_ned = np.asarray(wind_ned, dtype=float)

    mass = _mass_properties(preset)
    # J-R7.59.6 — launch-site latitude → BODY-FORCE gravity (Page 2.2 latitude physics-reach finding).
    # This is the path that actually bends the trajectory: the dominant force on
    # the rocket is gravity, and the EOM (EquationsOfMotion) takes it from this
    # gravity_model, NOT from the atmosphere's (EOM-unused) reported g field. So
    # making latitude reach the FLIGHT means switching the gravity model — the
    # earlier atmosphere-latitude wiring alone left the trajectory bit-identical
    # (g0_lat_ feeds only AtmosphereProperties.g / h_geopotential, which the EOM
    # ignores). When a launch latitude is authored we switch from the flat-earth
    # Constant g (9.80665 m/s²) to WGS84 Somigliana anchored at the pad, so an
    # equator launch (g≈9.780) and a pole launch (g≈9.832) genuinely fly
    # different trajectories (~0.5 % g spread). None ⇒ Constant + zero origin
    # (bit-exact legacy: every raw-preset run, the verify/gcs harnesses, the
    # e2e suite and the frozen baselines, Rule #20). Somigliana uses lat + alt
    # only (longitude does not change |g|), so the origin longitude stays 0;
    # origin altitude = launch_altitude_m keeps the gravity datum consistent
    # with the atmosphere MSL offset.
    # GEODETIC_TARGET_ECEF §6 — 'ecef' selects the round-earth J2 gravity model
    # (the non-effective model that makes the folded centrifugal safe). J2 +
    # Coriolis + centrifugal are all longitude-invariant by axial symmetry (zonal
    # harmonics + Earth rotation about the z-axis), so the origin longitude stays
    # 0 like the Somigliana path; launch_latitude_deg is guaranteed non-None by
    # the guard above. flat_ned / None falls through to the unchanged
    # latitude→Somigliana / else→Constant legacy logic (bit-exact, Rule #20).
    # Rule #108 (single source): the gravity model + WGS-84 origin decision
    # lives in ONE helper reused by the nav-filter bridge (see
    # resolve_launch_site_gravity_ned) so the plant and the filters can never
    # disagree on which gravity is being flown.
    _gravity_model, _origin_lla = _resolve_gravity_model_and_origin(
        is_ecef=_is_ecef,
        round_earth_gravity_model=round_earth_gravity_model,
        launch_latitude_deg=launch_latitude_deg,
        launch_longitude_deg=launch_longitude_deg,
        launch_altitude_m=launch_altitude_m,
        launch_altitude_hae_m=launch_altitude_hae_m,
    )
    dynamics = m13_py.eom.RocketDynamics(
        mass_dry=preset.mass_dry,
        mass_propellant=preset.mass_propellant,
        gravity_model=_gravity_model,
        origin_lla=_origin_lla,
        use_inertia_derivative=preset.use_inertia_derivative,
        inertia_derivative_max_norm=0.0,
        inertia_derivative_dt=1e-3,
        enable_coriolis_force=_use_coriolis,
        enable_centrifugal_force=_use_centrifugal,
        # J-GEO-ECEF slice 1b-A — frame-honest (ECEF-evaluated) gravity on the
        # round-earth path: removes the launch-fixed-NED basis-rotation error
        # (~0.46 m/s² / 4.7% of g at 300 km). Only the 'ecef' frame turns it on;
        # flat_ned stays byte-exact.
        frame_honest_gravity=_is_ecef,
        mass_properties_model=mass,
    )
    # Explicit request data outranks the catalog.  Otherwise the catalog's
    # live turbine deck is the source of truth; only vehicles without such a
    # declaration fall back to the legacy solid CSV path.
    effective_propulsion_override = propulsion_override
    if (
        effective_propulsion_override is None
        and preset.catalog_propulsion_override is not None
    ):
        effective_propulsion_override = (
            preset.catalog_propulsion_override.model_copy(
                update={"propellant_mass_kg": float(preset.mass_propellant)}
            )
        )
    propulsion, propulsion_report = _build_propulsion(
        preset,
        effective_propulsion_override,
        mass_override=mass_override,
    )

    # J-AER-OVR — resolve the catalog manifest path so ``_make_aero`` can
    # consume real CSVs when available. Aliases (e.g. ``single_stage_tactical``)
    # resolve to the booster of the canonical entry; missing entries fall
    # through to the synthetic path.
    catalog_yaml_path: Optional[Path] = None
    catalog = _run_catalog
    canonical_name = preset_name
    if canonical_name not in catalog and canonical_name in _PRESET_ALIASES:
        canonical_name = _PRESET_ALIASES[canonical_name]
    entry = catalog.get(canonical_name)
    if entry is not None:
        catalog_yaml_path = entry.booster.yaml_path

    # J-R7.7.5.23 — Resolve the effective fin_location from the topmost
    # stage so the wizard's Page 1.3 choice (tail / canard / both)
    # reaches the C++ geometric `AerodynamicsConfig.fin_location` enum.
    # Signed Cnd/Cmd tables define force/moment direction. Stages_override path
    # writes per-stage `fin_location` into `StagePreset.fin_location`;
    # catalog rockets fall back to None ⇒ C++ default Tail (bit-exact).
    effective_fin_location = _resolve_effective_fin_location(preset)
    # Rule #31 — Resolve fin count from the topmost stage so the C++
    # AerodynamicsConfig.n_fins scales CN_control correctly (Barrowman:
    # CN ∝ n_fins). Catalog rockets carry fin_count on their StagePreset;
    # wizard-authored stages set it via stages_override.
    effective_fin_count = 4
    if preset.stages:
        top = preset.stages[-1]
        fc = getattr(top, "fin_count", None)
        if fc is not None and isinstance(fc, int) and 2 <= fc <= 8:
            effective_fin_count = fc
    # J-R7.31.26 — Resolve effective fin_config (X / +) from the
    # topmost stage so it reaches the C++ `AerodynamicsConfig.fin_config`
    # field and drives the fin mixing matrix (`aerodynamics.cpp:433-441`).
    # Pre-J-R7.31.26 the value was computed for a dead-code roll-phase
    # calc below but NEVER forwarded to the aero constructor — the
    # AerodynamicsModel always built with FinConfig::X (the pybind
    # default). Multi-stage rockets with booster=X + warhead=+ silently
    # ran +-config warheads with X-config mixing.
    # @req SR-DSN-MULTISTAGE-AERO-001 Rule #16 G3 closure
    effective_fin_config = _resolve_effective_fin_config(preset)
    # WING_LIFTING_SURFACE_MODELING_PLAN.md Phase D — resolve the rocket-level
    # lifting surface once and fold its CN (lift) + CA (induced drag) onto the
    # body aero grid (Rule #16: the wing actually flies). preset.wing_set is
    # None for the wingless fleet ⇒ the increments are identically 0 ⇒
    # bit-exact (Rule #20). Single source of truth is the C++ wing_lift
    # estimator via _wing_geom_from_dict (Rule #23).
    #
    # J-WING-AERO-TOGGLE — a SHAPE-ONLY wing (wing_set.aero_active == False) is
    # NOT injected onto the runtime aero grid: its aero is already baked into the
    # base deck (ANSYS/CFD CSV), so re-injecting the model-wing would double-count
    # it (Rule #34). The wing still renders in 3-D + feeds the design-time
    # analytical stack; only this runtime CSV increment is skipped. Missing key /
    # True ⇒ bit-exact injection (Rule #20).
    _preset_wing_set = getattr(preset, "wing_set", None)
    _wing_aero_active = not (
        isinstance(_preset_wing_set, dict) and _preset_wing_set.get("aero_active", True) is False
    )
    _wing_geom = _wing_geom_from_dict(_preset_wing_set) if _wing_aero_active else None
    aero, aero_report = _make_aero(
        preset,
        catalog_yaml_path=catalog_yaml_path,
        override_grid=aero_override,
        override_filename=aero_override_filename,
        aero_table_overrides=aero_table_overrides,
        user_ca_multiplier=user_ca_multiplier,
        sideslip_angle_policy_override=user_sideslip_angle_policy,
        ca_angle_policy_override=_effective_root_ca_angle_policy,
        # J-MC.15-PHASE16-K — CN + CM multipliers (default 1.0 ⇒ bit-
        # exact baseline). Operator authors them via RunRequest.{cn,cm}_
        # multiplier; MC perturbs them via {cn_alpha,cm_q}_sigma_pct.
        user_cn_multiplier=user_cn_multiplier,
        user_cm_multiplier=user_cm_multiplier,
        # J-MC.AERO.TIER2.WIRE (2026-06-07) — Phase 16 K Tier-2 (10 new
        # MC dispersion dimensions) reach _make_aero, which forwards to
        # the winning aero builder (override / catalog CSV / synthetic),
        # which forwards to AerodynamicsModel constructor → C++
        # AerodynamicsConfig. Defaults (1.0/0.0) keep every existing
        # caller bit-exact (Rule #20). @req Rule #16 closes the
        # «dispersions reach RunRequest but never reach the simulator»
        # gap. See MOCK_DEBT::mc-dispersion-aero-tier2-make-aero-wire-
        # pending for the founding history.
        user_cy_multiplier=user_cy_multiplier,
        user_clp_multiplier=user_clp_multiplier,
        user_cnr_multiplier=user_cnr_multiplier,
        user_cn_delta_multiplier=user_cn_delta_multiplier,
        user_cm_delta_multiplier=user_cm_delta_multiplier,
        user_cp_shift_m=user_cp_shift_m,
        user_magnus_multiplier=user_magnus_multiplier,
        user_base_drag_multiplier=user_base_drag_multiplier,
        user_compressibility_multiplier=user_compressibility_multiplier,
        user_fin_effectiveness_multiplier=user_fin_effectiveness_multiplier,
        apply_high_mach_correction=apply_high_mach_correction,
        high_mach_cone_half_angle_deg=high_mach_cone_half_angle_deg,
        fin_location=effective_fin_location,
        n_fins=effective_fin_count,
        fin_config=effective_fin_config,
        wing=_wing_geom,
    )
    # J-R7.31.26 — The legacy `effective_roll_phase` calc below was
    # dead code (computed but never consumed by ActuatorModel). The
    # actual fin mixing now flows through `_make_aero(fin_config=...)`
    # above where it belongs (cfg.fin_config in AerodynamicsConfig).
    # Kept the calc here as a comment marker so future readers know
    # the dead-code removal happened intentionally:
    #   effective_roll_phase = math.pi/4 (X) or 0.0 (Plus) — see
    #   aerodynamics.cpp:433-441 for the in-engine equivalent.
    # J-R7.31.27 — Rule #16 G4: the ActuatorModel n_actuators now follows
    # the effective fin count for n_fins ≤ 4 (3-fin Y-tail uses 3
    # actuators). For n_fins=6/8 the actuator stays at 4 channels (the 4
    # control channels map to {pitch, yaw, roll, spare} in the aero mixing
    # matrix, not individual fins). The Simulator builds a cmd_vec matching
    # the actuator's n_actuators. The aero mixing matrix
    # (aerodynamics.cpp compute_state) now has proper branches for 3/6/8
    # fins with geometrically correct pitch/yaw/roll mapping.
    #
    # The `rule-16-g4-fin-count-variable-mixing` informational warning in
    # `_warnings.py::collect_stage_fin_count_warnings` surfaces the active
    # mixing model to the operator on every run with fin_count != 4.
    #
    # @req SR-DSN-MULTISTAGE-AERO-001 Rule #16 G4 closure
    # J-ACT-MODEL — Simulation fin-servo model (Stage 3.5 GNC). When the
    # operator authored a fin-servo model it arrives as `actuator_override`
    # (degrees on the wire); fold it in here so the simulated servo
    # dynamics (lag, deflection + rate limits) match the plant the
    # autopilot was designed against. None ⇒ the generic defaults below
    # (tau=0.025, ±15°, 300°/s) — bit-exact with every pre-J-ACT-MODEL run.
    # This controls servo DYNAMICS only; n_actuators follows the effective
    # fin count (see J-R8.VARIABLE-FIN above). @req SR-DSN-ACTUATOR-MODEL-WIRE-001 Rule #16
    _act_kind = (
        str(actuator_override.get("kind", "first_order"))
        if actuator_override
        else "first_order"
    )
    # J-R8.VARIABLE-FIN — The ActuatorModel n_actuators now follows the
    # effective fin count for n_fins ≤ 4 (3-fin Y-tail uses 3 actuators).
    # For n_fins=6/8 the actuator stays at 4 channels (the 4 control
    # channels map to {pitch, yaw, roll, spare} in the aero mixing matrix,
    # not individual fins). The Simulator always builds a 4-element cmd_vec;
    # for n_fins=3 the 4th element is ignored by the aero mixing. The aero
    # mixing matrix (aerodynamics.cpp compute_state) now has proper branches
    # for 3/6/8 fins with geometrically correct pitch/yaw/roll mapping.
    # @req SR-DSN-MULTISTAGE-AERO-001 Rule #16 G4 closure
    _act_n = 4
    if effective_fin_count == 3:
        _act_n = 3
    if _act_kind == "second_order_delay":
        if not actuator_override:
            raise ValueError(
                "second_order_delay actuator requires an authored profile")
        _act_integration_mode = str(
            actuator_override.get(
                "integration_mode", "zero_order_hold_per_update"
            )
        )
        if _act_integration_mode not in (
            "zero_order_hold_per_update",
            "legacy_gill_output_phase_fifo",
        ):
            raise ValueError(
                "unsupported second_order_delay actuator integration_mode="
                f"{_act_integration_mode!r}"
            )
        _act_wn = float(actuator_override["natural_frequency_rad_s"])
        _act_zeta = float(actuator_override["damping_ratio"])
        actuator = m13_py.actuator.SecondOrderActuatorModel(
            wn=_act_wn,
            zeta_wn=_act_zeta * _act_wn,
            delta_max=float(
                actuator_override["hard_stop_max_deg"]) * D2R,
            delta_min=float(
                actuator_override["hard_stop_min_deg"]) * D2R,
            rate_max=float(actuator_override["rate_max_dps"]) * D2R,
            n_actuators=_act_n,
            delay_steps=int(actuator_override["delay_steps"]),
            terminal_delay_steps=int(
                actuator_override["terminal_delay_steps"]),
            delay_buffer_size=int(
                actuator_override["delay_buffer_size"]),
            limit_position_derivative_only=(
                actuator_override["rate_limit_mode"]
                == "position_derivative"
            ),
            hard_stop_enabled=bool(
                actuator_override["hard_stop_enabled"]),
            integration_mode=(
                1
                if _act_integration_mode
                == "legacy_gill_output_phase_fifo"
                else 0
            ),
        )
    elif _act_kind in ("first_order", "ideal"):
        _act_tau = 0.025
        _act_delta_max = 15.0 * D2R
        _act_delta_min = -15.0 * D2R
        _act_rate_max = 300.0 * D2R
        if actuator_override:
            _act_tau = float(
                actuator_override.get("tau_servo_s", 0.025))
            _act_delta_max = float(
                actuator_override.get("delta_max_deg", 15.0)) * D2R
            _act_delta_min = float(
                actuator_override.get("delta_min_deg", -15.0)) * D2R
            _act_rate_max = float(
                actuator_override.get("rate_max_dps", 300.0)) * D2R
        actuator = m13_py.actuator.ActuatorModel(
            tau_servo=_act_tau,
            delta_max=_act_delta_max,
            delta_min=_act_delta_min,
            rate_max=_act_rate_max,
            n_actuators=_act_n,
            ideal_dynamics=(_act_kind == "ideal"),
        )
    else:
        raise ValueError(
            f"Unsupported actuator model kind: {_act_kind!r}")
    flight_phase = m13_py.flight_phase.FlightPhaseManager(
        burnout_time=(
            preset.stages[0].burn_time_s
            if preset.stages
            else preset.burn_time_s
        ),
        launch_hold_s=0.0,
        burnout_phase_hold_s=0.0,
        auto_arm=True,
        # J-AIR.2.1 (G3) — decide from actual propulsion capability, not the
        # mission label. A high-T/W air-launched glide weapon must still execute
        # Armed→PoweredAscent→burnout before entering glide.
        start_in_free_flight=_resolve_start_in_free_flight(
            preset,
            bool(start_in_free_flight),
        ),
        # J-AIR.GNC.REALIZE.2 — RANGE-aware terminal homing handoff range (m).
        # Hands off CoastAscent→Terminal once within this slant range of the
        # target (the simulator passes the live range via the runner's target
        # feed), so PN engages NEAR the target. Enabled ONLY for a CRUISE run
        # (the caller passes it): a cruise descends shallowly and reaches the
        # target's down-range still high, so an altitude-only handoff fires far
        # from the target — the range handoff fixes that. A GLIDE keeps the
        # altitude handoff (it dives at the target from altitude, so crossing the
        # terminal altitude IS near the target — the range handoff would engage PN
        # too early and HURT it, verified). 0 ⇒ altitude/apogee path (glide +
        # every non-air run).
        terminal_range_m=float(terminal_homing_range_m),
    )

    # Validate stabilization_mode (the schema already constrains the
    # public surface, but build_simulator is also called from tests
    # and the operator-mode endpoints).
    mode_enum = _STABILIZATION_MODE_MAP.get(stabilization_mode)
    if mode_enum is None:
        raise ValueError(
            f"Unknown stabilization_mode {stabilization_mode!r}; "
            f"expected one of {sorted(_STABILIZATION_MODE_MAP)}"
        )

    # Pass the shared mass model so ablation, separation/fault effects,
    # and mass-property telemetry operate on the simulator's live state.
    #
    # R3.8.8 / R3.8.9 — the Simulator binding accepts both ``ablation``
    # and ``spin_model`` as optional shared_ptr kwargs. We omit either
    # kwarg entirely on the legacy path so pybind11 doesn't need to
    # convert Python ``None`` to the custom holder type (which it
    # historically refuses for default-constructed ``shared_ptr``).
    # J-R7.59.6 — thread the Stage 2.2 launch-site latitude into the atmosphere's
    # latitude-dependent ISA surface gravity. None ⇒ the legacy 24.5° reference
    # (bit-exact, Rule #20). Pydantic Field(ge=-90, le=90) + the Page 2.2
    # clampLat guard the wire; the AtmosphereModel ctor re-asserts the envelope
    # (compute_gravity_params, Rule #32 native-caller defense).
    _atm_latitude_rad = (
        launch_latitude_deg * D2R
        if launch_latitude_deg is not None
        else _DEFAULT_ATMOSPHERE_LATITUDE_RAD
    )
    # J-ENV-MSIS — pick the atmosphere source. None ⇒ legacy 7-point ISA
    # (bit-exact, Rule #20). A profile id reads the frozen sealed climatology
    # CSV and feeds the SAME AtmosphereModel via the SAME surface-condition
    # scaling (D3). Tier-2 density offset threads into both paths.
    if atmosphere_profile_id:
        _atmosphere_model = _atmosphere_from_profile(
            atmosphere_profile_id,
            wind_profile=wind_profile,
            latitude_rad=_atm_latitude_rad,
            surface_temperature_c=surface_temperature_c,
            surface_pressure_hpa=surface_pressure_hpa,
            humidity_pct=humidity_pct,
            density_offset_frac=atmosphere_density_offset_frac,
            launch_altitude_m=launch_altitude_m,
        )
    else:
        _atmosphere_model = _standard_atmosphere(
            wind_profile=wind_profile,
            latitude_rad=_atm_latitude_rad,
            # R7.PAGE27 — Stage 2.6 surface conditions reach the run atmosphere.
            surface_temperature_c=surface_temperature_c,
            surface_pressure_hpa=surface_pressure_hpa,
            humidity_pct=humidity_pct,
            # J-ATM-DENSITY-OFFSET-REACH — the ISA (default, no-profile) path
            # previously dropped this, so atmosphere_density_offset_frac was a
            # dead knob for every catalog run that did not select a profile
            # (Rule #99 input-influence / Rule #16 runtime-reach violation).
            # 0.0 default keeps existing runs bit-exact (Rule #20).
            density_offset_frac=atmosphere_density_offset_frac,
        )
    sim_kwargs: Dict[str, Any] = dict(
        config=cfg,
        dynamics=dynamics,
        atmosphere=_atmosphere_model,
        propulsion=propulsion,
        aerodynamics=aero,
        actuator=actuator,
        flight_phase=flight_phase,
        mass_model=mass,
        stabilization_mode=mode_enum,
    )
    if enable_ablation:
        sim_kwargs["ablation"] = _build_ablation_model(
            preset,
            material=ablation_material,
            tps_thickness_mm=tps_thickness_mm,
        )
    if mode_enum == m13_py.sim.StabilizationMode.Spin:
        sim_kwargs["spin_model"] = _build_spin_model(
            body_diameter_m=spin_body_diameter_m,
            magnus_coefficient=spin_magnus_coefficient,
            rolling_damping_coefficient=spin_rolling_damping_coefficient,
            # J-MC.AERO.TIER2.MAGNUS-WIRE (2026-06-07) — Phase 16 K
            # Tier-2 dispersion multiplier. Default 1.0 (Rule #20).
            # Closes the «captured-but-inert» honest gap that the Phase
            # 16 K Tier-2 wire-up left open: the AerodynamicsConfig
            # field exists and ships through the aero path, but the
            # Magnus moment is computed in SpinStabilizationModel
            # (not in AerodynamicsModel), so this is the wire that
            # actually scales the Magnus force at runtime.
            magnus_multiplier=user_magnus_multiplier,
        )
    sim = m13_py.sim.Simulator(**sim_kwargs)

    # J-R7.11.13a Phase F.13a — Per-stage aerodynamic models.
    #
    # Every multi-stage configuration gets one model in an index-aligned
    # vector.  Slot 0 is the intact launch vehicle; slot i>0 uses the
    # corresponding stage's complete physical reference contract
    # (S_ref/L_ref/D_body/nominal CG).  Table selection is orthogonal:
    # a per-stage CSV wins when present, otherwise the same/root table is
    # rebuilt against the stage contract.  Reusing the rocket-level model
    # after separation is forbidden because it silently reintroduces the
    # full-vehicle moment reference.
    #
    # @req SR-DSN-MULTISTAGE-AERO-001
    if entry is not None and entry.is_multi_stage and len(preset.stages) >= 2:
        per_stage_aero: List[Any] = []
        for stage_idx in range(len(preset.stages)):
            stage_contract = _stage_aero_preset(preset, stage_idx)
            if (
                _reference_stage_separation is not None
                and stage_idx
                == _reference_stage_separation["post_separation_stage_index"]
            ):
                stage_contract = dataclasses.replace(
                    stage_contract,
                    S_ref=_reference_stage_separation[
                        "post_separation_reference_area_m2"
                    ],
                )
            stage_yaml = (
                entry.stages[stage_idx].yaml_path
                if stage_idx < len(entry.stages)
                else entry.booster.yaml_path
            )
            # Page 1.7 authoring is stage-scoped. A nested stage command wins
            # for that stage; the historical rocket-level command remains a
            # stage-0 compatibility channel. Absent commands inherit the
            # corresponding catalog stage deck.
            stage_wire = _stage_aero_wire_inputs(
                stages_override[stage_idx]
                if stages_override is not None
                and stage_idx < len(stages_override)
                else {}
            )
            stage_override_grid = (
                stage_wire.grid
                if stage_wire.grid is not None
                else (aero_override if stage_idx == 0 else None)
            )
            stage_override_name = (
                stage_wire.filename
                if stage_wire.grid is not None
                else (aero_override_filename if stage_idx == 0 else None)
            )
            stage_table_overrides = (
                stage_wire.tables
                if stage_wire.tables is not None
                else (aero_table_overrides if stage_idx == 0 else None)
            )
            stage_damping_units = (
                stage_wire.damping_units
                if stage_wire.tables is not None
                else (user_damping_units if stage_idx == 0 else None)
            )
            if stage_damping_units is not None:
                stage_contract = dataclasses.replace(
                    stage_contract,
                    damping_units=stage_damping_units,
                )
            operator_stage_aero = bool(
                stage_wire.authored
                or (
                    stage_idx == 0
                    and (aero_override is not None or aero_table_overrides)
                )
            )
            # J-R7.AERO-CA-PERSTAGE (2026-05-23) — per-stage CA multiplier.
            # When the operator authored a per-stage `ca_multiplier`
            # on Page 1.7's per-stage tab, the corresponding
            # `stages_override[stage_idx].ca_multiplier` overrides the
            # rocket-level scalar for THIS stage only. None ⇒ rocket-
            # level value applies (bit-exact pre-J-R7.AERO-CA-PERSTAGE
            # path). Out-of-range values were already rejected by the
            # Pydantic [0.1, 10.0] bounds on `StageOverrideSpec`.
            # @req SR-DSN-MULTISTAGE-AERO-001 Rule #16
            stage_ca_mult = user_ca_multiplier
            stage_sideslip_policy = user_sideslip_angle_policy
            stage_ca_angle_policy = user_ca_angle_policy
            if stages_override is not None and stage_idx < len(stages_override):
                _per_stage_ca = stages_override[stage_idx].get("ca_multiplier")
                if _per_stage_ca is not None:
                    stage_ca_mult = float(_per_stage_ca)
                _per_stage_sideslip = stages_override[stage_idx].get(
                    "sideslip_angle_policy"
                )
                if _per_stage_sideslip is not None:
                    stage_sideslip_policy = str(_per_stage_sideslip)
                _per_stage_ca_angle = stages_override[stage_idx].get(
                    "ca_angle_policy"
                )
                if _per_stage_ca_angle is not None:
                    stage_ca_angle_policy = str(_per_stage_ca_angle)
            # Rule #5 closure — per-stage fin_location. Each stage's
            # aero gets its own fin choice instead of the rocket-level
            # `effective_fin_location` (which was always the topmost
            # stage's value). Booster: tail, warhead: canard now works
            # honestly across the separation event.
            stage_fin_loc = (
                preset.stages[stage_idx].fin_location if stage_idx < len(preset.stages) else None
            ) or effective_fin_location
            stage_fin_count = (
                getattr(preset.stages[stage_idx], "fin_count", None)
                if stage_idx < len(preset.stages)
                else None
            )
            if not isinstance(stage_fin_count, int) or not (2 <= stage_fin_count <= 8):
                stage_fin_count = effective_fin_count
            # J-R7.31.26 — Per-stage fin_config (X / +) reaches the C++
            # fin mixing matrix per stage. Falls back to rocket-level
            # `effective_fin_config` when a stage did not author one
            # (bit-exact with the pre-J-R7.31.26 path which always
            # used the pybind default FinConfig.X).
            # @req SR-DSN-MULTISTAGE-AERO-001 Rule #16 G3 closure
            stage_fin_cfg = (
                getattr(preset.stages[stage_idx], "fin_config", None)
                if stage_idx < len(preset.stages)
                else None
            ) or effective_fin_config
            try:
                stage_aero, _ = _make_aero(
                    stage_contract,
                    catalog_yaml_path=stage_yaml,
                    override_grid=stage_override_grid,
                    override_filename=stage_override_name,
                    aero_table_overrides=stage_table_overrides,
                    user_ca_multiplier=stage_ca_mult,
                    sideslip_angle_policy_override=stage_sideslip_policy,
                    ca_angle_policy_override=stage_ca_angle_policy,
                    user_cn_multiplier=user_cn_multiplier,
                    user_cm_multiplier=user_cm_multiplier,
                    user_cy_multiplier=user_cy_multiplier,
                    user_clp_multiplier=user_clp_multiplier,
                    user_cnr_multiplier=user_cnr_multiplier,
                    user_cn_delta_multiplier=user_cn_delta_multiplier,
                    user_cm_delta_multiplier=user_cm_delta_multiplier,
                    user_cp_shift_m=user_cp_shift_m,
                    user_magnus_multiplier=user_magnus_multiplier,
                    user_base_drag_multiplier=user_base_drag_multiplier,
                    user_compressibility_multiplier=(user_compressibility_multiplier),
                    user_fin_effectiveness_multiplier=(user_fin_effectiveness_multiplier),
                    apply_high_mach_correction=apply_high_mach_correction,
                    high_mach_cone_half_angle_deg=high_mach_cone_half_angle_deg,
                    fin_location=stage_fin_loc,
                    n_fins=stage_fin_count,
                    fin_config=stage_fin_cfg,
                    wing=_wing_geom if stage_idx == 0 else None,
                )
                per_stage_aero.append(stage_aero)
            except (FileNotFoundError, ValueError, OSError) as exc:
                if operator_stage_aero:
                    raise ValueError(
                        "operator-authored aerodynamic data failed for "
                        f"stage {stage_idx + 1} ({stage_yaml}): "
                        f"{type(exc).__name__}: {exc}"
                    ) from exc
                # Rule #13 — visible degradation, but preserve the stage's
                # identity.  A rocket-level model is NOT a safe fallback:
                # its moment reference and geometry belong to another body.
                logger.warning(
                    "Per-stage aero CSV failed for stage %d (%s): "
                    "%s: %s — falling back to stage-referenced synthetic aero",
                    stage_idx,
                    stage_yaml,
                    type(exc).__name__,
                    exc,
                )
                stage_fallback, _ = _make_aero(
                    stage_contract,
                    catalog_yaml_path=None,
                    override_grid=(aero_override if stage_idx == 0 else None),
                    override_filename=(aero_override_filename if stage_idx == 0 else None),
                    aero_table_overrides=(aero_table_overrides if stage_idx == 0 else None),
                    user_ca_multiplier=stage_ca_mult,
                    sideslip_angle_policy_override=stage_sideslip_policy,
                    ca_angle_policy_override=stage_ca_angle_policy,
                    user_cn_multiplier=user_cn_multiplier,
                    user_cm_multiplier=user_cm_multiplier,
                    user_cy_multiplier=user_cy_multiplier,
                    user_clp_multiplier=user_clp_multiplier,
                    user_cnr_multiplier=user_cnr_multiplier,
                    user_cn_delta_multiplier=user_cn_delta_multiplier,
                    user_cm_delta_multiplier=user_cm_delta_multiplier,
                    user_cp_shift_m=user_cp_shift_m,
                    user_magnus_multiplier=user_magnus_multiplier,
                    user_base_drag_multiplier=user_base_drag_multiplier,
                    user_compressibility_multiplier=(user_compressibility_multiplier),
                    user_fin_effectiveness_multiplier=(user_fin_effectiveness_multiplier),
                    apply_high_mach_correction=apply_high_mach_correction,
                    high_mach_cone_half_angle_deg=(high_mach_cone_half_angle_deg),
                    fin_location=stage_fin_loc,
                    n_fins=stage_fin_count,
                    fin_config=stage_fin_cfg,
                    wing=_wing_geom if stage_idx == 0 else None,
                )
                per_stage_aero.append(stage_fallback)
                aero_report = dataclasses.replace(
                    aero_report,
                    source=f"degraded_stage_{stage_idx}:{aero_report.source}",
                )
        sim.set_per_stage_aero_models(per_stage_aero)

    elif stages_override and len(preset.stages) >= 2:
        # Wizard-blank per-stage aero (Rule #16 closure).
        #
        # Wizard-blank multi-stage drafts have no catalog entry
        # (`entry is None`), so the catalog-CSV block above is skipped.
        # When the operator picks different aero presets per stage on
        # Page 1.7 (e.g. "tactical-tail" for booster, "minimum-drag"
        # for sustainer), each stage's `aero_preset` field carries the
        # choice. We resolve each into a catalog-CSV or synthetic-
        # fallback AerodynamicsModel so the Simulator swaps grids on
        # separation — same mechanism as Phase F.13a but driven by
        # wizard authoring instead of catalog SSOT.
        #
        # When `aero_preset` is None, the rocket-level TABLE is reused by
        # rebuilding it against the active stage's reference contract.  The
        # rocket-level MODEL itself may only occupy slot 0; reusing it in an
        # upper-stage slot would leak the full-vehicle CG/S/L/D after separation.
        # Translate wizard `AERO_PRESETS` enum values to catalog ids
        # before checking whether any stage authored a per-stage choice.
        # Sentinels resolve to None. `custom-csv` carries a mandatory nested
        # grid and therefore rebuilds from that stage-owned deck; `empty`
        # inherits the root source with the current stage reference tuple.
        # @req SR-DSN-MULTISTAGE-AERO-001 Rule #14
        resolved_stage_presets = [
            _resolve_wizard_aero_preset(sov.get("aero_preset")) for sov in stages_override
        ]
        # A complete vector is mandatory even when every optional per-stage
        # aero selector is null: the reference contract itself changes on
        # separation and therefore requires a distinct upper-stage model.
        if len(resolved_stage_presets) == len(preset.stages):
            per_stage_aero_w: List[Any] = []
            # J-R7.31.26 — Wizard-blank branch also needs the `has_any_per_stage_cfg`
            # gate to fire when ANY stage authored a per-stage fin_config
            # different from the rocket-level effective_fin_config. Pre-fix,
            # "operator wants booster=X but warhead=+ with both aero presets
            # null" silently fell through to the rocket-level cached `aero`
            # (which always carried X-config). Now the swap branch runs
            # whenever the wizard differentiated preset OR ca_multiplier OR
            # fin_config between stages.
            # @req SR-DSN-MULTISTAGE-AERO-001 Rule #16 G3 closure
            for stage_idx, (sov, resolved_id) in enumerate(
                zip(stages_override, resolved_stage_presets)
            ):
                stage_contract = _stage_aero_preset(preset, stage_idx)
                if (
                    _reference_stage_separation is not None
                    and stage_idx
                    == _reference_stage_separation[
                        "post_separation_stage_index"
                    ]
                ):
                    stage_contract = dataclasses.replace(
                        stage_contract,
                        S_ref=_reference_stage_separation[
                            "post_separation_reference_area_m2"
                        ],
                    )
                stage_wire = _stage_aero_wire_inputs(sov)
                stage_override_grid_w = (
                    stage_wire.grid
                    if stage_wire.grid is not None
                    else (aero_override if stage_idx == 0 else None)
                )
                stage_override_name_w = (
                    stage_wire.filename
                    if stage_wire.grid is not None
                    else (aero_override_filename if stage_idx == 0 else None)
                )
                stage_table_overrides_w = (
                    stage_wire.tables
                    if stage_wire.tables is not None
                    else (aero_table_overrides if stage_idx == 0 else None)
                )
                stage_damping_units_w = (
                    stage_wire.damping_units
                    if stage_wire.tables is not None
                    else (user_damping_units if stage_idx == 0 else None)
                )
                if stage_damping_units_w is not None:
                    stage_contract = dataclasses.replace(
                        stage_contract,
                        damping_units=stage_damping_units_w,
                    )
                operator_stage_aero_w = bool(
                    stage_wire.authored
                    or (
                        stage_idx == 0
                        and (aero_override is not None or aero_table_overrides)
                    )
                )
                # Per-stage fin_location override (Rule #16) — wizard's
                # Page 1.3 choice reaches each stage's aero model.
                stage_fin_loc = sov.get("fin_location") or effective_fin_location
                stage_fin_count = sov.get("fin_count")
                if not isinstance(stage_fin_count, int) or not (2 <= stage_fin_count <= 8):
                    stage_fin_count = effective_fin_count
                # J-R7.31.26 — Per-stage fin_config (X / +). Falls back to
                # `effective_fin_config` (topmost stage) when the operator
                # did not author one — bit-exact pre-J-R7.31.26 path.
                # @req SR-DSN-MULTISTAGE-AERO-001 Rule #16 G3 closure
                stage_fin_cfg_w = sov.get("fin_config") or effective_fin_config
                # J-R7.AERO-CA-PERSTAGE (2026-05-23) — per-stage CA multiplier
                # for the wizard-blank branch. Mirror of the catalog Tier 1
                # block above. None ⇒ rocket-level scalar applies (bit-exact
                # pre-J-R7.AERO-CA-PERSTAGE path).
                # @req SR-DSN-MULTISTAGE-AERO-001 Rule #16
                _per_stage_ca = sov.get("ca_multiplier")
                stage_ca_mult_w = (
                    float(_per_stage_ca) if _per_stage_ca is not None else user_ca_multiplier
                )
                _per_stage_sideslip = sov.get("sideslip_angle_policy")
                stage_sideslip_policy_w = (
                    str(_per_stage_sideslip)
                    if _per_stage_sideslip is not None
                    else user_sideslip_angle_policy
                )
                _per_stage_ca_angle = sov.get("ca_angle_policy")
                stage_ca_angle_policy_w = (
                    str(_per_stage_ca_angle)
                    if _per_stage_ca_angle is not None
                    else user_ca_angle_policy
                )
                stage_aero_common = {
                    "sideslip_angle_policy_override": stage_sideslip_policy_w,
                    "ca_angle_policy_override": stage_ca_angle_policy_w,
                    "user_cn_multiplier": user_cn_multiplier,
                    "user_cm_multiplier": user_cm_multiplier,
                    "user_cy_multiplier": user_cy_multiplier,
                    "user_clp_multiplier": user_clp_multiplier,
                    "user_cnr_multiplier": user_cnr_multiplier,
                    "user_cn_delta_multiplier": user_cn_delta_multiplier,
                    "user_cm_delta_multiplier": user_cm_delta_multiplier,
                    "user_cp_shift_m": user_cp_shift_m,
                    "user_magnus_multiplier": user_magnus_multiplier,
                    "user_base_drag_multiplier": user_base_drag_multiplier,
                    "user_compressibility_multiplier": (user_compressibility_multiplier),
                    "user_fin_effectiveness_multiplier": (user_fin_effectiveness_multiplier),
                    "apply_high_mach_correction": apply_high_mach_correction,
                    "high_mach_cone_half_angle_deg": (high_mach_cone_half_angle_deg),
                    "fin_location": stage_fin_loc,
                    "n_fins": stage_fin_count,
                    "fin_config": stage_fin_cfg_w,
                    "wing": _wing_geom if stage_idx == 0 else None,
                }
                if resolved_id is None:
                    # Wizard sent None or a sentinel ('custom-csv'/'empty').
                    # When the per-stage CA differs from rocket-level OR the
                    # per-stage fin_config differs (J-R7.31.26), we cannot
                    # reuse the cached `aero` model (it carries the wrong
                    # CA_multiplier OR FinConfig inside the C++ constructor);
                    # we rebuild via the synthetic path so the per-stage
                    # values reach the C++ AerodynamicsModel. When both
                    # match rocket-level, reusing `aero` is bit-exact.
                    # @req SR-DSN-MULTISTAGE-AERO-001 Rule #16 G3 closure
                    ca_matches = _per_stage_ca is None or stage_ca_mult_w == user_ca_multiplier
                    cfg_matches = (
                        sov.get("fin_config") is None or stage_fin_cfg_w == effective_fin_config
                    )
                    fin_geometry_matches = (
                        sov.get("fin_location") is None and sov.get("fin_count") is None
                    )
                    if (
                        stage_idx == 0
                        and ca_matches
                        and cfg_matches
                        and fin_geometry_matches
                        and not stage_wire.authored
                    ):
                        per_stage_aero_w.append(aero)
                    else:
                        stage_aero_w_fb, _ = _make_aero(
                            stage_contract,
                            catalog_yaml_path=(
                                entry.booster.yaml_path if entry is not None else None
                            ),
                            override_grid=stage_override_grid_w,
                            override_filename=stage_override_name_w,
                            aero_table_overrides=stage_table_overrides_w,
                            user_ca_multiplier=stage_ca_mult_w,
                            **stage_aero_common,
                        )
                        per_stage_aero_w.append(stage_aero_w_fb)
                    continue
                try:
                    # The translated catalog id has a real aero CSV in
                    # `web/public/data/rocket_models/<id>/aero_coeffs.csv`
                    # so we resolve its manifest path to pick the
                    # catalog Tier 2 grid (not the synthetic fallback).
                    stage_catalog_path: Optional[Path] = None
                    _stage_entry = _run_catalog.get(resolved_id)
                    if _stage_entry is not None:
                        stage_catalog_path = _stage_entry.booster.yaml_path
                    stage_aero_w, _ = _make_aero(
                        stage_contract,
                        catalog_yaml_path=stage_catalog_path,
                        override_grid=stage_override_grid_w,
                        override_filename=stage_override_name_w,
                        aero_table_overrides=stage_table_overrides_w,
                        user_ca_multiplier=stage_ca_mult_w,
                        **stage_aero_common,
                    )
                    per_stage_aero_w.append(stage_aero_w)
                except (KeyError, ValueError, FileNotFoundError, OSError) as exc:
                    if operator_stage_aero_w:
                        raise ValueError(
                            "operator-authored aerodynamic data failed for "
                            f"stage {stage_idx + 1}: "
                            f"{type(exc).__name__}: {exc}"
                        ) from exc
                    # Rule #13 — visible degradation without crossing the
                    # stage identity boundary.  Rebuild a synthetic table
                    # against the same stage contract; never append `aero` for
                    # an upper stage because it carries the full-vehicle ref.
                    logger.warning(
                        "Per-stage wizard aero preset %r (resolved %r) "
                        "failed: %s: %s — falling back to stage-referenced "
                        "synthetic aero",
                        sov.get("aero_preset"),
                        resolved_id,
                        type(exc).__name__,
                        exc,
                    )
                    stage_fallback, _ = _make_aero(
                        stage_contract,
                        catalog_yaml_path=None,
                        override_grid=None,
                        override_filename=None,
                        aero_table_overrides=None,
                        user_ca_multiplier=stage_ca_mult_w,
                        **stage_aero_common,
                    )
                    per_stage_aero_w.append(stage_fallback)
                    aero_report = dataclasses.replace(
                        aero_report,
                        source=f"degraded_wizard_aero:{aero_report.source}",
                    )
            sim.set_per_stage_aero_models(per_stage_aero_w)
        else:
            raise ValueError(
                "per-stage aero contract mismatch: "
                f"resolved {len(resolved_stage_presets)} stage selectors for "
                f"{len(preset.stages)} physical stages"
            )

    # Per-stage TPS is independent of catalog topology. Wizard-authored stages
    # can turn a single-stage base preset into a multi-stage vehicle, so keeping
    # this under ``entry.is_multi_stage`` silently dropped their thermal data.
    _configure_per_stage_ablation(
        sim,
        preset,
        enable_ablation=enable_ablation,
        ablation_material=ablation_material,
        tps_thickness_mm=tps_thickness_mm,
        nose_radius_m=nose_radius_m,
    )

    # Per-stage reduced-order structural geometry. Root wall authoring belongs
    # only to stage 0; later stages require their own catalog wall. A missing
    # slot is explicit None so separation cannot retain the booster's model.
    # No hidden material strengths or safety limits are injected here.
    # @req SR-STR-WIRE-001
    structural_models: List[Optional[Any]] = []
    for stage_index, stage in enumerate(preset.stages):
        stage_wall_m = float(
            getattr(stage, "wall_thickness_m", 0.0) or 0.0
        )
        if stage_index == 0 and stage_wall_m <= 0.0:
            stage_wall_m = float(
                getattr(preset, "wall_thickness_m", 0.0) or 0.0
            )
        stage_diameter_m = float(
            getattr(stage, "body_diameter_m", None)
            or preset.body_diameter_m
        )
        if stage_wall_m <= 0.0:
            structural_models.append(None)
            continue
        spec = m13_py.structural.StructuralSpec()
        spec.wall_thickness_m = stage_wall_m
        spec.tube_outer_radius_m = stage_diameter_m * 0.5
        structural_models.append(m13_py.structural.StructuralModel(spec))

    if structural_models and any(
        model is not None for model in structural_models
    ):
        sim.set_per_stage_structural_models(structural_models)

    # J-R7.21.21 — Attach the launch-platform constraint (Rule #16). The
    # Page 2.3 LauncherTypePicker chose a non-'free_body' archetype; build the
    # registered ILauncherModel from its id + per-archetype config and hand it
    # to the simulator. The attach happens BEFORE the caller's
    # ``sim.initialize(...)`` so the launcher is armed with the launch-site
    # pose (it constrains the early flight phase until release). 'free_body'
    # and None stay on the bit-exact no-launcher path (the C++
    # ``attach_launcher_model`` also detaches free_body defensively). A bad
    # ``launcher_config`` raises ValueError via JIHAD_ASSERT, which the
    # ``/api/runs`` handler maps to HTTP 422 (Rule #13 fail-loud).
    if launcher_type and launcher_type != "free_body":
        # J-R7.21.21-F3 — size the launcher's dimensional fields to the rocket
        # (preset.L_ref + body_diameter_m) instead of the C++ canonical
        # defaults (e.g. a 1 m tube for a 5 m rocket); an explicit
        # launcher_config (the future J-R7.21.16 form) still wins per-field.
        # Schema-clamped so the C++ validator never 422s a well-formed rocket
        # (Rule #16 / #36 — see _resolve_launcher_config).
        resolved_launcher_cfg = _resolve_launcher_config(
            launcher_type,
            launcher_config,
            float(getattr(preset, "L_ref", 0.0) or 0.0),
            float(getattr(preset, "body_diameter_m", 0.0) or 0.0),
        )
        sim.attach_launcher(launcher_type, resolved_launcher_cfg)

    # J-MC.15-PHASE17-LN (2026-06-07) — Apply post-build asymmetry hooks:
    #
    # 1. CG y/z offset (lateral + vertical) — captured above from
    #    `mass_override.wet.{cg_y_m, cg_z_m}`. Applied via
    #    `MassPropertiesModel.shift_cg(0, dy, dz)` after the model is
    #    built (the dx is already in xcg_full/xcg_dry via the existing
    #    rocket-level mass_override branch). Default 0.0 ⇒ no shift ⇒
    #    bit-exact pre-J-MC.15-PHASE17-LN baseline (Rule #20).
    # 2. Thrust misalignment (pitch + yaw) — captured from the run-level
    #    `propulsion_override.thrust_misalignment_{pitch,yaw}_deg`.
    #    Applied via `Simulator.set_thrust_misalignment(p_rad, y_rad)`.
    #    Default 0.0 ⇒ pure axial ⇒ bit-exact baseline.
    #
    # Both hooks are no-ops when their inputs are 0.0; the apply is
    # cheap (a few arithmetic ops + a setter call) so we wire them
    # unconditionally rather than gating behind an if-non-zero check.
    if (_cg_y_offset_m != 0.0 or _cg_z_offset_m != 0.0) and hasattr(sim, "mass_model"):
        # Note: MassPropertiesModel is owned by Simulator and accessed
        # via the `mass_model` accessor (pybind read-only property).
        # shift_cg is additive on the existing CG path so re-application
        # would double-shift; the apply is intentional and one-shot here.
        try:
            sim.mass_model.shift_cg(0.0, float(_cg_y_offset_m), float(_cg_z_offset_m))
        except (AttributeError, RuntimeError):
            # Fail-soft: if shift_cg isn't exposed (older pybind builds)
            # the offset is silently dropped. Tracked in MOCK_DEBT until
            # the pybind shift_cg binding is verified across all targets.
            pass

    # Thrust misalignment from propulsion_override (always-wired hook).
    # The propulsion_override arg is Optional[Any] — typically a dict
    # from `Pydantic.model_dump()` but tolerant of both shapes via the
    # _get_misalign helper. Default 0.0 ⇒ pure axial (no setter call).
    def _get_misalign_deg(po, field: str) -> float:
        if po is None:
            return 0.0
        if isinstance(po, dict):
            return float(po.get(field, 0.0) or 0.0)
        return float(getattr(po, field, 0.0) or 0.0)

    _thrust_pitch_deg = _get_misalign_deg(effective_propulsion_override, "thrust_misalignment_pitch_deg")
    _thrust_yaw_deg = _get_misalign_deg(effective_propulsion_override, "thrust_misalignment_yaw_deg")
    if _thrust_pitch_deg != 0.0 or _thrust_yaw_deg != 0.0:
        sim.set_thrust_misalignment(
            math.radians(_thrust_pitch_deg),
            math.radians(_thrust_yaw_deg),
        )

    # J-MC.15.THRUST-MOMENT-ARM — nozzle station for moment arm.
    # Priority: explicit propulsion_override > catalog stage > L_ref fallback.
    # 0.0 ⇒ no moment arm (bit-exact legacy, Rule #20).
    def _get_optional_float(po, field: str):
        if po is None:
            return None
        if isinstance(po, dict):
            v = po.get(field)
        else:
            v = getattr(po, field, None)
        if v is None:
            return None
        return float(v)

    _nozzle_station = _get_optional_float(effective_propulsion_override, "nozzle_exit_station_from_nose_m")
    if _nozzle_station is None or _nozzle_station <= 0.0:
        if preset.stages and preset.stages[0].nozzle_station_from_nose_m > 0.0:
            _nozzle_station = preset.stages[0].nozzle_station_from_nose_m
        elif preset.L_ref > 0.0:
            _nozzle_station = preset.L_ref
        else:
            _nozzle_station = 0.0
    if _nozzle_station > 0.0:
        sim.set_nozzle_station_m(float(_nozzle_station))

    return sim, aero_report, propulsion_report


def vertical_launch_quat() -> np.ndarray:
    """Quaternion for pitch=+90° (body +X aligned with NED -Z)."""
    half = math.pi / 4.0
    return np.array([math.cos(half), 0.0, math.sin(half), 0.0])
