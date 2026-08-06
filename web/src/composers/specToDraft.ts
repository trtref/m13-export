import type { RocketSpec, FinSet, RocketStageV2 } from '@/types/rocket'
import type { RocketManifestEntry } from '@/api/rockets'
import type {
  CanardGeomSpec,
  MassPropertiesSpec,
  StageSpec,
  VehicleDraft,
  VehicleFamily,
  MissionClass,
  StageRole,
  StageSeparationMode,
  WingSetSpec,
} from '@/types/vehicle'
import {
  CANONICAL_FAMILIES,
  buildDefaultAerodynamics,
  buildDefaultThermal,
  freshVehicleDraft,
  STAGE_ROLES,
  STAGE_SEPARATION_MODES,
} from '@/types/vehicle'
import { resolveHighMachCorrections } from '@/types/highMachPolicy.generated'
import { deriveAeroPreset } from '@/composers/deriveAeroPreset'
import { resolveFullConfigurationCg } from '@/composers/_massWeightedCg'
import {
  buildStagePropulsion,
  catalogThrustCurveRefFromStageV2,
} from '@/composers/loadCatalogPropulsion'
import { aggregateComponentStageMass } from '@/composers/stageMassReadiness'

/**
 * Reverse converter: hydrate a `VehicleDraft` from a loaded `RocketSpec` so
 * the Library "Open" / "Clone & modify" actions can pre-fill the wizard
 * (DESIGN_VISION §3.0).
 *
 * Fields the wizard owns (mission class, materials, etc.) that aren't
 * present in `rocket_properties.yaml` get sensible defaults that the user
 * can adjust on the matching wizard page.
 */
export function vehicleDraftFromSpec(
  spec: RocketSpec,
  manifestEntry?: RocketManifestEntry,
): VehicleDraft {
  const draft = freshVehicleDraft()

  // Identity — clone branch keeps the original id pinned so we can audit.
  //
  // Family resolution order (J-R7.7.5.7 — Rule #14 follow-up):
  //   1. `spec._v2.meta.family` — the rocket YAML's canonical family.
  //      Post-migration this is always one of CANONICAL_FAMILIES, so it
  //      preserves the precise classification (e.g. `anti_tank_atgm` for
  //      Qabthah1 instead of the bucketed `single_stage_tactical`).
  //   2. `manifestEntry.family` — the index.json bucket label (`tactical`
  //      / `sounding` / `glide`). Used only as a fallback for callers
  //      that load the spec without the v2 metadata block.
  draft.name = spec.name || spec.id || 'Unnamed'
  draft.family =
    inferFamily(spec._v2?.meta?.family) ?? inferFamily(manifestEntry?.family)
  draft.source = 'clone'
  draft.cloneSource = spec.id
  // J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — atomic co-write of
  // `physicsLineage` alongside `cloneSource`. The library-clone path is
  // the ONE place in the codebase where both fields are non-null and
  // equal (the backend's 3-arm cross-validator in vehicles.py enforces
  // `cloneSource === physicsLineage.representativeId` on this arm).
  // Family-default + scratch leave `cloneSource` null and let
  // `physicsLineage` alone carry the origin (or absence thereof).
  draft.physicsLineage = {
    kind: 'library-clone',
    representativeId: spec.id,
    recordedAt: new Date().toISOString(),
  }

  // Mission class — staging-only inference (per SR-DSN-TAXONOMY-002).
  draft.missionClass = inferMissionClass(spec.num_stages)
  draft.stageMassSemantics = spec.stage_mass_semantics ?? 'component_stack'

  // Frame
  // FrameMaterial was REMOVED 2026-05-12 — no consumer in the simulator
  // actually read it (vaporware cleanup).
  //
  // Rule #16 + Rule #14 Gap #1 closure — read the catalog wall thickness
  // (``spec.wall_thickness_m``, populated by the loader from the v2 YAML
  // ``geometry.wall_thickness_m``). Pre-fix, this site hard-coded 2 mm
  // regardless of what the catalog said, so cloning a 3 mm-wall rocket
  // silently produced a 2 mm-wall draft. The loader defaults the field to
  // 0.002 m when absent, so legacy catalog rockets without an explicit
  // ``wall_thickness_m`` stay bit-exact at 2 mm.
  draft.frame = {
    length_m: spec.ref_length_m,
    diameter_m: spec.ref_diameter_m,
    finenessRatio:
      spec.ref_diameter_m > 0 ? spec.ref_length_m / spec.ref_diameter_m : 0,
    wallThicknessMm: spec.wall_thickness_m * 1000,
    // A catalog clone starts by inheriting the exact catalog wing. Materialise
    // the geometry for honest display/baseline comparison; no tombstone means
    // no operator deletion has occurred.
    wingSet: spec.wing_set ? ({ ...spec.wing_set } as WingSetSpec) : null,
    wingRemoved: null,
  }

  // Stages — derived from num_stages + config_type. Names follow the
  // Booster / Sustainer / Stage N convention used elsewhere in the wizard.
  draft.stages = buildStages(spec)

  // Mass / inertia — pull straight from the YAML.
  //
  // F-2 closure (J-F2.WIZARD-CG-FULL-SEMANTIC, 2026-06-05). The catalog
  // YAML exposes the propellant CENTROID (`cg_propellant_body_m`), NOT
  // the vehicle CG at the wet state. Pre-fix this site piped the
  // propellant centroid straight into `wet.cg_x_m`, which is
  // semantically the vehicle's full-tank CG and used downstream by the
  // WASM Barrowman + the C++ simulator's initial mass tensor. The
  // wizard's live stability badge therefore disagreed with the catalog's
  // own cached `stability.static_margin_calibers` by ~0.12 cal on
  // Qabthah1 (over the Rule #18 ±0.05 cal threshold). The shared
  // helper first preserves an authored `cg_full_body_m` (the GOZ/SAIER
  // source publishes this higher-fidelity value), then falls back to the
  // mass-weighted formula only when full-configuration CG is absent.
  // `tools/compute_rocket_stability.py` uses the identical precedence.
  //
  // @req SR-DSN-CG-FULL-VEHICLE-001
  // @req Rule #15 (root cause) + Rule #18 + Rule #23 + Rule #74
  const propellantMass = spec.propellant_mass_kg || 0
  const dryMass = spec.mass_dry_kg || 0
  if (dryMass + propellantMass > 0) {
    const cgDry = spec.cg_dry_body_m?.[0] ?? spec.ref_length_m * 0.5
    const cgPropellant =
      spec.cg_propellant_body_m?.[0] ?? spec.ref_length_m * 0.55
    const cgFullVehicle = resolveFullConfigurationCg(
      dryMass,
      propellantMass,
      cgDry,
      cgPropellant,
      spec.cg_full_body_m?.[0],
    )
    const inertiaDry = spec.inertia_dry_kgm2 ?? [0, 0, 0]
    const inertiaFull = spec.inertia_full_kgm2 ?? inertiaDry
    const massProperties: MassPropertiesSpec = {
      wet: {
        mass_kg: dryMass + propellantMass,
        cg_x_m: cgFullVehicle,
        inertia_kgm2: inertiaFull,
      },
      dry: {
        mass_kg: dryMass,
        cg_x_m: cgDry,
        inertia_kgm2: inertiaDry,
      },
    }
    draft.massProperties = massProperties
    // Only an explicit snapshot manifest lets the root intact-vehicle anchor
    // replace record zero. Count alone carries no physical meaning.
    if (draft.stageMassSemantics === 'configuration_snapshots') {
      draft.stages[0].massProperties = massProperties
      draft.stages[0].length_m = spec.ref_length_m
    }
  }
  if (
    draft.stageMassSemantics === 'component_stack' &&
    draft.stages.length > 1
  ) {
    draft.massProperties = aggregateComponentStageMass(draft.stages)
  }

  // J-R11.8.4-FOLLOWUP — Defensive preservation of the Stage 1.5b
  // seeker authoring slot. `freshVehicleDraft()` already returns
  // `seekerConfig: null` (see web/src/types/vehicle.ts), but we
  // explicitly mirror that contract here so a future refactor that
  // hand-builds the draft cannot silently drop the historical field.
  // Runtime seeker authoring belongs solely to the GNC draft (Stage 3.3b).
  //
  // @req SR-SEE-WIRE-001 SR-R11.8.4-FOLLOWUP-001
  draft.seekerConfig = null

  // Aerodynamics + thermal — seed the SAME canonical defaults the Page 1.7
  // / Page 1.8 bootstrap watchEffects apply on first visit. Pre-fix this
  // function left both `null`, so the Sandbox baseline (`useBaseline` →
  // this function) disagreed with the live draft the moment the operator
  // navigated through Stage 1.7 / 1.8 (the page bootstrap set the defaults
  // while the baseline stayed null) — an UNTOUCHED clone then reported two
  // phantom "modifications" (Rule #34 / #36 false positives). Seeding here
  // makes the baseline and the draft agree from clone time, and the page
  // bootstraps become no-ops (their `=== null` guard never fires). The aero
  // preset is pre-derived from family + first-stage fin location so it
  // already equals what the page family-watcher converges to (no post-seed
  // correction → no phantom preset diff). Rule #23 single source of truth.
  draft.aerodynamics = buildDefaultAerodynamics(
    deriveAeroPreset(draft.family, draft.stages[0]?.finLocation ?? 'tail'),
    draft.frame?.diameter_m ?? null,
  )
  // Non-authoritative consumers (for example the external-flight importer)
  // still use this local converter. Mirror every catalog aerodynamic field
  // represented by VehicleDraft; authoritative forks and comparison
  // baselines come from the server-owned draft seed.
  const catalogAero = spec._v2?.aero
  const catalogReferenceDiameter = catalogAero?.reference_diameter_m
  if (
    typeof catalogReferenceDiameter === 'number' &&
    Number.isFinite(catalogReferenceDiameter) &&
    catalogReferenceDiameter > 0
  ) {
    draft.aerodynamics.referenceDiameterM = catalogReferenceDiameter
  }
  if (
    catalogAero?.damping_units === 'per_radian' ||
    catalogAero?.damping_units === 'per_degree'
  ) {
    draft.aerodynamics.dampingUnits = catalogAero.damping_units
  }
  const catalogSideslipPolicy = catalogAero?.sideslip_angle_policy
  if (
    catalogSideslipPolicy === 'three_dimensional_velocity' ||
    catalogSideslipPolicy === 'axial_yaw_plane'
  ) {
    draft.aerodynamics.sideslipAnglePolicy = catalogSideslipPolicy
  }
  if (
    catalogAero?.ca_angle_policy === 'total_angle' ||
    catalogAero?.ca_angle_policy === 'pitch_plane_alpha'
  ) {
    draft.aerodynamics.caAnglePolicy = catalogAero.ca_angle_policy
  }
  draft.aerodynamics.enableHighMachCorrections = resolveHighMachCorrections(
    catalogAero?.enable_high_mach_corrections,
  )
  draft.thermal = buildDefaultThermal()

  // Authoring metadata — treat as a fresh draft authored *now*.
  const nowIso = new Date().toISOString()
  draft.createdAt = nowIso
  draft.lastEditedAt = nowIso

  return draft
}

// ── Helpers ──────────────────────────────────────────────────────────────────

// Rule #14 — Explicit UI-label → canonical-family mapping.
//
// Background: the rocket library manifest (`/data/rocket_models/index.json`)
// stores `family` as a short UI label (`'tactical'`, `'sounding'`, `'glide'`)
// because the catalog predates the J-R3.1.7 canonical taxonomy work. The
// canonical taxonomy (`vehicle_taxonomy.generated.ts::CANONICAL_FAMILIES`)
// expects fully-qualified ids like `'single_stage_tactical'`. Without this
// table, every library "Open" produced `draft.family = null`, which then
// tripped Stage 1.0 into prompting the user to re-pick a family they had
// already implicitly chosen — and surfaced as a 422 from
// `POST /api/vehicles` on every catalog open.
//
// Adding a new label here is allowed; adding a new *canonical* id is NOT
// (those must come from the codegen pipeline that consumes the YAML
// source-of-truth).
//
// @req SR-DSN-TAXONOMY-001 (canonical) + Rule #14 (cross-language schema parity)
const MANIFEST_LABEL_TO_CANONICAL: Readonly<Record<string, VehicleFamily>> = {
  tactical: 'single_stage_tactical',
  // sounding REMOVED J-R7.7.5.23 — sounding_rocket family out of scope.
  glide: 'hypersonic_glide_vehicle',
}

function inferFamily(raw?: string): VehicleFamily | null {
  if (!raw) return null
  // First, accept canonical ids verbatim (any new caller that already
  // produces a fully-qualified family name short-circuits the lookup).
  if ((CANONICAL_FAMILIES as readonly string[]).includes(raw)) {
    return raw as VehicleFamily
  }
  // Fall back to the manifest UI-label table. Anything not in either map
  // is rejected here rather than silently coerced — see SR-DSN-TAXONOMY-001.
  return MANIFEST_LABEL_TO_CANONICAL[raw] ?? null
}

function inferMissionClass(numStages: number): MissionClass {
  // Staging-only — dynamics regime (glide/cruise/intercept) is captured by
  // `family`, not by mission_class (SR-DSN-TAXONOMY-002).
  const n = Math.max(1, numStages || 1)
  if (n === 1) return 'single-stage'
  if (n === 2) return 'two-stage'
  return 'multi-stage'
}

function buildStages(spec: RocketSpec): StageSpec[] {
  const n = Math.max(1, spec.num_stages || 1)
  const fc = spec.config_type ?? 'X'
  // Prefer the canard count if tail fins are absent (canard-only spec).
  const finCount = spec.tailFins?.count ?? spec.canardFins?.count ?? 4
  // GAPS §1: derive finLocation from the catalog's declared fin_location.
  // Pre-fix: this code inferred finLocation from the presence of visual
  // tailFins/canardFins on the spec. Historical inferGeometry() created
  // tail fins even for canard-only rockets; the renderer now follows the same
  // strict truth table, but the authored enum remains the primary source of
  // truth so a future visual projection cannot redefine physical hardware.
  const finLocation: StageSpec['finLocation'] = spec.fin_location ?? 'tail'
  // J-R7.7.5.9 — Hydrate canard geometry from the catalog. Without
  // this, every cloned ATGM/AAM arrived at Page 1.3 with
  // `canardGeom: null`, the design-feedback adapter's F1 fix could
  // not honour the canard contribution to static margin, and the
  // wizard's Live Preview rebuilt the rocket as tail-only.
  // The canardGeom propagation closes that loop end-to-end.
  const hasCanard = spec.canardFins != null
  const canardGeom: CanardGeomSpec | null = hasCanard
    ? canardGeomFromFinSet(spec.canardFins!)
    : null

  // J-R31-Page12-GAP-A closure (Rule #31 deep inspection 2026-05-24).
  //
  // Pre-fix, `buildStages` ignored every per-stage attribute the catalog
  // YAML carried physical per-stage geometry and topology. A clone therefore
  // landed in the wizard with:
  //
  //   * Page 1.2 multi-stage block showing equal-split lengths (heuristic
  //     `frame.length_m / n`) instead of the catalog's authored
  //     7.621 m booster + 2.332 m warhead.
  //   * `stages_override[].length_m` shipping the wrong heuristic value
  //     to the simulator, so the post-cold-stage `set_reference_length`
  //     in `simulator.cpp:549` used the wrong L_ref for the surviving
  //     stack — aero coefficients wrong from separation onward.
  //   * `role` + `separation_mode` reverting to the implicit per-position
  //     defaults (booster=boost+cold, sustainer=sustain+cold) regardless
  //     of what the catalog explicitly declared.
  //
  // The catalog data is read from two sources:
  //
  //   1. `spec.stage_geometries[i].length_m` — populated by
  //      `stageGeometriesFromV2` in `web/src/api/rockets.ts`. Today this
  //      is a mass-weighted split of the rocket-level body length; the
  //      Phase E catalog layout will eventually carry explicit per-stage
  //      length on each `stages/<id>/rocket_properties.yaml`.
  //
  //   2. `spec._v2.stages[i]` — the v2 YAML stage block, which carries
  //      physical `role` and `separation_mode`. Event timing is not Vehicle
  //      authority and is deliberately not projected into the draft.
  //
  // Fields propagated when the catalog YAML carries them:
  //
  //   * `massProperties` — when the v2 stage's `mass` block includes
  //     `cg_dry_body_m` + `cg_propellant_body_m` + `inertia_dry` +
  //     `inertia_full`, we build a full `MassPropertiesSpec` (wet + dry
  //     anchors) and propagate it to the draft. This closes the
  //     `catalog-clone-per-stage-cg-inertia-gap` MOCK_DEBT — the per-stage
  //     CG/inertia data was already in the `stages/<id>/` subdirectory
  //     files and is now mirrored into the main YAML's `stages[].mass`.
  //     When the YAML stage lacks CG/inertia (single-stage rockets or
  //     older catalog entries), `massProperties` stays `null` and
  //     `_apply_stage_overrides` falls back to the slender-cylinder
  //     heuristic — the documented bit-exact path.
  //
  //   * `aerodynamics` / `thermal` — the catalog declares these at the
  //     rocket level (`spec.aerodynamics`, `spec.thermal`); per-stage
  //     authoring is a Phase E wizard-only feature. Leaving them `null`
  //     keeps the legacy single-grid behaviour, matching how the
  //     simulator already reads `spec._v2.aero` / `thermal` blocks.
  //
  // @req SR-DSN-MULTISTAGE-LENGTH-001 SR-DSN-MULTISTAGE-ROLE-001
  //      SR-DSN-MULTISTAGE-SEPARATION-001
  //      Rule #16 Page 1.2 GAP A closure
  const stageGeoms = spec.stage_geometries
  const yamlStages = spec._v2?.stages

  const out: StageSpec[] = []
  for (let i = 0; i < n; i++) {
    const idx = i + 1
    const yamlStage = yamlStages?.[i]
    const stageGeometry = yamlStage?.geometry
    const name =
      idx === 1 ? 'Booster' : idx === 2 ? 'Sustainer' : `Stage ${idx}`

    // Per-stage axial length — single-stage rockets carry the full body
    // length on the rocket-level frame already, so the per-stage value
    // is only forwarded for multi-stage stacks (matches the wizard's
    // per-stage block visibility gate, `isMultiStage` in Page 1.2).
    const lengthM =
      n >= 2 && stageGeometry?.length_m != null
        ? Number(stageGeometry.length_m)
        : n >= 2 && stageGeoms?.[i]?.length_m != null
          ? Number(stageGeoms[i].length_m)
          : null
    const stageFinConfig: StageSpec['finConfig'] =
      stageGeometry?.fin_config_type === '+' ||
      stageGeometry?.fin_config_type === 'X'
        ? stageGeometry.fin_config_type
        : fc
    const stageFinCount =
      typeof stageGeometry?.fin_count === 'number' &&
      Number.isInteger(stageGeometry.fin_count) &&
      stageGeometry.fin_count >= 2 &&
      stageGeometry.fin_count <= 8
        ? stageGeometry.fin_count
        : finCount
    const stageFinLocation: StageSpec['finLocation'] =
      stageGeometry?.fin_location_kind === 'tail' ||
      stageGeometry?.fin_location_kind === 'canard' ||
      stageGeometry?.fin_location_kind === 'both'
        ? stageGeometry.fin_location_kind
        : finLocation
    const stageFinSetId =
      typeof stageGeometry?.fin_set_id === 'string' &&
      stageGeometry.fin_set_id.length > 0
        ? stageGeometry.fin_set_id
        : typeof spec._v2?.geometry?.fin_set_id === 'string'
          ? spec._v2.geometry.fin_set_id
          : null
    const isIntactConfigurationSnapshot =
      spec.stage_mass_semantics === 'configuration_snapshots' && i === 0
    const stageDryMassKg = isIntactConfigurationSnapshot
      ? spec.mass_dry_kg
      : (yamlStage?.mass?.mass_dry_kg ??
        (n === 1 ? (spec.mass_dry_kg ?? 0) : 0))
    const stagePropellantMassKg = isIntactConfigurationSnapshot
      ? spec.propellant_mass_kg
      : (yamlStage?.mass?.mass_propellant_kg ??
        (n === 1 ? (spec.propellant_mass_kg ?? 0) : 0))
    const thrustCurveRef = yamlStage
      ? catalogThrustCurveRefFromStageV2(yamlStage, spec.id)
      : null

    const separationDevice =
      i < n - 1 && yamlStage?.separation_device
        ? {
            enabled: yamlStage.separation_device.enabled,
            thrusterCount: yamlStage.separation_device.thruster_count,
            forcePerThrusterN: yamlStage.separation_device.force_per_thruster_n,
            durationS: yamlStage.separation_device.duration_s,
            axialCantDeg: yamlStage.separation_device.axial_cant_deg,
            ringStationFromNoseM:
              yamlStage.separation_device.ring_station_from_nose_m,
            ringRadiusM: yamlStage.separation_device.ring_radius_m,
            clockingOffsetDeg: yamlStage.separation_device.clocking_offset_deg,
          }
        : null

    out.push({
      index: idx,
      name,
      finConfig: stageFinConfig,
      finCount: stageFinCount,
      finLocation: stageFinLocation,
      finSetId: stageFinSetId,
      separationDevice,
      // Configuration snapshots may share one physical fin set while its
      // relative classification changes after separation. Only a snapshot
      // that actually declares canards receives forward-surface geometry.
      canardGeom:
        stageFinLocation === 'canard' || stageFinLocation === 'both'
          ? canardGeom
          : null,
      role: _coerceStageRole(yamlStage?.role),
      separationMode: _coerceStageSeparationMode(yamlStage?.separation_mode),
      massProperties: _buildStageMassProperties(yamlStage),
      aerodynamics: null,
      thermal: null,
      length_m: lengthM,
      propulsion: yamlStage
        ? buildStagePropulsion(
            yamlStage,
            name,
            stageDryMassKg,
            stagePropellantMassKg,
            null,
            thrustCurveRef,
          )
        : null,
    })
  }
  return out
}

// ── v2-YAML → wizard enum coercion ──────────────────────────────────────────
//
// The v2 YAML loader (`api/rockets.ts::parseRocketYaml`) does not validate
// `role` / `separation_mode` against the canonical enum lists — it accepts
// any string. The wizard draft holds the strongly-typed `StageRole` /
// `StageSeparationMode` union, so we gate the catalog value through a
// runtime check. Unknown values land as `null` (the documented "implicit
// default" path) instead of corrupting the draft.

function _coerceStageRole(raw: unknown): StageRole | null {
  if (typeof raw !== 'string') return null
  return (STAGE_ROLES as readonly string[]).includes(raw)
    ? (raw as StageRole)
    : null
}

function _coerceStageSeparationMode(raw: unknown): StageSeparationMode | null {
  if (typeof raw !== 'string') return null
  return (STAGE_SEPARATION_MODES as readonly string[]).includes(raw)
    ? (raw as StageSeparationMode)
    : null
}

/**
 * Build a per-stage `MassPropertiesSpec` from the v2 YAML stage's `mass`
 * block when it carries CG + inertia data. Returns `null` when any of the
 * required fields are missing — the caller (`buildStages`) leaves the
 * draft's `massProperties` null in that case, preserving the legacy
 * slender-cylinder heuristic fallback in `_apply_stage_overrides`.
 *
 * The wet CG is computed via the same mass-weighted formula used for the
 * rocket-level CG (`massWeightedCgFullVehicle`), ensuring per-stage and
 * rocket-level CGs use identical math (Rule #23 single source of truth).
 *
 * @req SR-DSN-MULTISTAGE-MASS-001
 *      Closes MOCK_DEBT::catalog-clone-per-stage-cg-inertia-gap
 */
function _buildStageMassProperties(
  yamlStage: RocketStageV2 | undefined,
): MassPropertiesSpec | null {
  if (!yamlStage?.mass) return null
  const m = yamlStage.mass
  const dryMass = m.mass_dry_kg
  const propMass = m.mass_propellant_kg
  if (typeof dryMass !== 'number' || typeof propMass !== 'number') return null
  if (dryMass <= 0) return null

  const cgDry = m.cg_dry_body_m?.[0]
  const cgProp = m.cg_propellant_body_m?.[0]
  const cgFullAuthored = m.cg_full_body_m?.[0]
  const inertiaDry = m.inertia_dry
  const inertiaFull = m.inertia_full
  if (
    typeof cgDry !== 'number' ||
    (typeof cgFullAuthored !== 'number' && typeof cgProp !== 'number')
  )
    return null
  if (!inertiaDry || !inertiaFull) return null
  if (
    typeof inertiaDry.Ixx !== 'number' ||
    typeof inertiaDry.Iyy !== 'number' ||
    typeof inertiaDry.Izz !== 'number'
  )
    return null
  if (
    typeof inertiaFull.Ixx !== 'number' ||
    typeof inertiaFull.Iyy !== 'number' ||
    typeof inertiaFull.Izz !== 'number'
  )
    return null

  const cgFull = resolveFullConfigurationCg(
    dryMass,
    propMass,
    cgDry,
    cgProp ?? cgDry,
    cgFullAuthored,
  )

  return {
    wet: {
      mass_kg: dryMass + propMass,
      cg_x_m: cgFull,
      inertia_kgm2: [inertiaFull.Ixx, inertiaFull.Iyy, inertiaFull.Izz],
    },
    dry: {
      mass_kg: dryMass,
      cg_x_m: cgDry,
      inertia_kgm2: [inertiaDry.Ixx, inertiaDry.Iyy, inertiaDry.Izz],
    },
  }
}

/**
 * Convert the catalog `FinSet` shape into the wizard-level
 * `CanardGeomSpec`. The two are 1:1 since J-R7.8.4 (the lone camelCase
 * outlier `sweepDeg` was renamed to `sweep_deg` to match the Pydantic
 * `CanardGeomSpec` and let the Rule #14 parity gate register the pair).
 * The mapping below stays explicit for documentation; verbatim so we
 * do not break the existing manifest contract.
 *
 * @req SR-DSN-CANARD-WIRE-001 (J-R7.7.5.8 follow-up)
 */
function canardGeomFromFinSet(fin: FinSet): CanardGeomSpec {
  return {
    root_chord_m: fin.root_chord_m,
    tip_chord_m: fin.tip_chord_m,
    span_m: fin.span_m,
    sweep_deg: fin.sweep_deg,
    thickness_m: fin.thickness_m,
    position_from_tail_m: fin.position_from_tail_m,
  }
}
