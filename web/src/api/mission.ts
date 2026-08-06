/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
/**
 * Canonical Stage-2 mission/vehicle projection consumed by the deterministic
 * reference generator. The retired approximate trajectory API has no client
 * surface.
 */
import type { VehicleDraft } from '@/types/vehicle'

// ---------------------------------------------------------------------------
// DTO types (mirror server/mission.py — keep them in lockstep)
// ---------------------------------------------------------------------------

export type MissionTypeName =
  | 'ballistic'
  | 'glide'
  | 'cruise'
  | 'intercept'
  | 'data_collection'

export type AreaShapeName = 'circle' | 'rectangle' | 'polygon'

export type MovingVehicleName = 'aircraft' | 'missile' | 'ground' | 'ship'

export type DataCollectionKindName = 'boost' | 'full_envelope' | 'endurance'

export interface LaunchSiteDTO {
  lat_rad: number
  lon_rad: number
  alt_m?: number
  surface_wind_ned?: [number, number, number]
}

export interface StationaryTargetDTO {
  kind: 'stationary'
  lat_rad: number
  lon_rad: number
  alt_m?: number
  cep_required_m?: number
  facility?: string
}

export interface MovingTargetDTO {
  kind: 'moving'
  init_lat_rad: number
  init_lon_rad: number
  init_alt_m?: number
  speed_mps: number
  heading_rad: number
  maneuverability_g?: number
  vehicle?: MovingVehicleName
}

export interface AreaTargetDTO {
  kind: 'area'
  shape: AreaShapeName
  geometry: number[]
}

export interface CruiseWaypointsDTO {
  kind: 'cruise'
  waypoints_lla: Array<[number, number, number]>
  cruise_alt_m?: number
  cruise_mach?: number
}

export interface DataCollectionGoalDTO {
  kind: 'data_collection'
  test_kind?: DataCollectionKindName
  measurement_goals?: string[]
}

export type TargetSpecDTO =
  | StationaryTargetDTO
  | MovingTargetDTO
  | AreaTargetDTO
  | CruiseWaypointsDTO
  | DataCollectionGoalDTO

export interface MissionConstraintsDTO {
  max_q_pa?: number
  max_g?: number
  max_heating_w_m2?: number
  geofence_radius_m?: number
}

export interface MissionEnvironmentDTO {
  wind_ned?: [number, number, number]
  density_factor?: number
  temperature_offset_K?: number
  atmosphere_profile_id?: string
}

/** Mission/vehicle inputs consumed and sealed by reference generation. */
export interface ReferenceMissionInput {
  rocket_model_id: string
  launch_site: LaunchSiteDTO
  /**
   * Operator-authored launch pose.  It is sealed into the generation request
   * identity even when the reference solver independently optimizes its own
   * authoring geometry.
   */
  launch_setup?: {
    elevation_deg: number
    azimuth_mode: "target" | "manual"
    azimuth_deg: number
    aiming_azimuth_offset_deg?: number
  } | null
  target: TargetSpecDTO
  env?: MissionEnvironmentDTO
  constraints?: MissionConstraintsDTO
  mission_type: MissionTypeName
  // J-STAGE1-MISSION-HANDOFF — wizard overrides so generation sees the
  // operator's edited frame/mass/payload instead of the catalog snapshot.
  // All optional ⇒ bit-exact legacy when absent. Mirrors RunRequest.
  mass_override?: MassOverrideWire | null
  stages_override?: StageOverrideWire[] | null
}

export interface MassOverrideWire {
  wet: { mass_kg: number; cg_x_m: number; inertia_kgm2?: [number, number, number] }
  dry: { mass_kg: number; cg_x_m: number; inertia_kgm2?: [number, number, number] }
}

export interface StageOverrideWire {
  name?: string
  mass_dry_kg?: number
  mass_propellant_kg?: number
  mass_properties?: MassOverrideWire | null
  // Propulsion data ensures generation uses the vehicle's real thrust/Isp,
  // rather than silently falling back to a catalog snapshot.
  isp_s?: number | null
  burn_time_s?: number | null
  nominal_thrust_N?: number | null
}

// ---------------------------------------------------------------------------
// SimulationScenarioDraft → reference-generator input
// ---------------------------------------------------------------------------

import {
  SIMULATION_SCENARIO_CONSTRAINTS_DEFAULTS,
  SIMULATION_SCENARIO_ENVIRONMENT_DEFAULTS,
  type SimulationScenarioDraft,
  type StationaryTargetSpec,
  type MovingTargetSpec,
  type AreaTargetSpec,
  type NoneTargetSpec,
} from '@/types/simulationScenario'
import type { StagePreviewInput } from '@/api/propulsionPreview'

const D2R = Math.PI / 180

// Extract the propulsion parameters that reference generation needs from the
// vehicle draft's per-stage propulsion spec.
function extractStagePropulsion(
  prop: StagePreviewInput | null | undefined,
): Pick<StageOverrideWire, 'isp_s' | 'burn_time_s' | 'nominal_thrust_N'> {
  if (!prop) return {}
  if (prop.kind === 'solid' && prop.solid) {
    return {
      isp_s: prop.solid.isp_s,
      burn_time_s: prop.solid.burn_time_s,
      nominal_thrust_N: prop.solid.nominal_thrust_N,
    }
  }
  if (prop.kind === 'liquid' && prop.liquid) {
    // Use vacuum Isp and derive burn time from propellant/flow-rate.
    const isp = prop.liquid.isp_vac_s
    const thrust = prop.liquid.nominal_thrust_vac_N * prop.liquid.throttle
    const mdot = thrust > 0 && isp > 0 ? thrust / (isp * 9.80665) : 0
    const burnTime = mdot > 0 ? prop.propellant_mass_kg / mdot : 0
    return {
      isp_s: isp,
      burn_time_s: burnTime > 0 ? burnTime : undefined,
      nominal_thrust_N: thrust,
    }
  }
  if (prop.kind === 'hybrid' && prop.hybrid) {
    // Mirror propulsion_preview._preview_hybrid: initial-port regression-rate
    // estimate, using signed authoring only (no catalog burn-time fallback).
    const h = prop.hybrid
    const burnAreaM2 = 2 * Math.PI * h.initial_port_radius_m * h.grain_length_m
    const oxidizerFlux =
      h.max_ox_flow_kg_s / (Math.PI * h.initial_port_radius_m ** 2 + 1e-9)
    const regressionRate = h.regression_a_m_s * oxidizerFlux ** h.regression_n
    const fuelFlow = 920 * burnAreaM2 * regressionRate
    const massFlow = Math.max(fuelFlow * (1 + h.of_design), 1e-3)
    const isp = h.isp_vac_design_s
    return {
      isp_s: isp,
      burn_time_s: prop.propellant_mass_kg / massFlow,
      nominal_thrust_N: massFlow * isp * 9.80665,
    }
  }
  // No finite-burn rocket parameters are derived for these propulsion kinds.
  return {}
}

export function missionDraftToReferenceInput(
  draft: SimulationScenarioDraft,
  rocketModelId: string,
  vehicleDraft?: VehicleDraft | null,
): ReferenceMissionInput | null {
  if (!draft.missionType || !draft.launchSite) return null
  const ls = draft.launchSite
  const target = targetFromDraft(draft)
  if (!target) return null

  // J-STAGE1-MISSION-HANDOFF — extract wizard overrides from the vehicle
  // draft so generation sees the operator's edited mass/payload instead
  // of the catalog snapshot. Mirrors useSimStore's run-request wiring.
  let massOverride: MassOverrideWire | null = null
  let stagesOverride: StageOverrideWire[] | null = null

  if (vehicleDraft) {
    // Single-stage mass override (Page 1.6)
    if (vehicleDraft.stages.length < 2 && vehicleDraft.massProperties) {
      const mp = vehicleDraft.massProperties
      massOverride = {
        wet: {
          mass_kg: mp.wet.mass_kg,
          cg_x_m: mp.wet.cg_x_m,
          inertia_kgm2: mp.wet.inertia_kgm2,
        },
        dry: {
          mass_kg: mp.dry.mass_kg,
          cg_x_m: mp.dry.cg_x_m,
          inertia_kgm2: mp.dry.inertia_kgm2,
        },
      }
    }

    // For single-stage vehicles, forward propulsion data via stages_override
    // so generation uses the vehicle's real Isp/thrust.
    // Previously only mass_override was sent, leaving thrust at catalog.
    if (vehicleDraft.stages.length < 2 && vehicleDraft.stages[0]?.propulsion) {
      const s = vehicleDraft.stages[0]
      const propFields = extractStagePropulsion(s.propulsion)
      if (propFields.isp_s != null) {
        stagesOverride = [{
          name: s.name,
          mass_dry_kg: s.propulsion!.dry_mass_kg,
          mass_propellant_kg: s.propulsion!.propellant_mass_kg,
          ...propFields,
        }]
      }
    }

    // Multi-stage per-stage overrides
    if (vehicleDraft.stages.length >= 2) {
      stagesOverride = vehicleDraft.stages
        .filter((s) => s.massProperties || s.propulsion)
        .map((s) => ({
          name: s.name,
          mass_dry_kg: s.propulsion?.dry_mass_kg,
          mass_propellant_kg: s.propulsion?.propellant_mass_kg,
          mass_properties: s.massProperties
            ? {
                wet: {
                  mass_kg: s.massProperties.wet.mass_kg,
                  cg_x_m: s.massProperties.wet.cg_x_m,
                  inertia_kgm2: s.massProperties.wet.inertia_kgm2,
                },
                dry: {
                  mass_kg: s.massProperties.dry.mass_kg,
                  cg_x_m: s.massProperties.dry.cg_x_m,
                  inertia_kgm2: s.massProperties.dry.inertia_kgm2,
                },
              }
            : null,
          // Forward propulsion so generation uses the
          // vehicle's real Isp/thrust, not the catalog's.
          ...extractStagePropulsion(s.propulsion),
        }))
      if (stagesOverride.length === 0) stagesOverride = null
      else stagesOverride = stagesOverride as StageOverrideWire[]
    }

  }

  return {
    rocket_model_id: rocketModelId,
    launch_site: {
      lat_rad: ls.lat_deg * D2R,
      lon_rad: ls.lon_deg * D2R,
      alt_m: ls.alt_m,
    },
    launch_setup: draft.launchSetup
      ? {
          elevation_deg: draft.launchSetup.elevation_deg,
          azimuth_mode: draft.launchSetup.azimuth_mode,
          azimuth_deg: draft.launchSetup.azimuth_deg,
          ...(draft.launchSetup.aiming_azimuth_offset_deg == null
            ? {}
            : {
                aiming_azimuth_offset_deg:
                  draft.launchSetup.aiming_azimuth_offset_deg,
              }),
        }
      : null,
    target,
    mission_type: missionTypeForDraft(draft.missionType),
    env: missionEnvironmentFromDraft(draft.environment),
    constraints: missionConstraintsFromDraft(draft.constraints),
    mass_override: massOverride,
    stages_override: stagesOverride,
  }
}

/** Resolve one catalog/lineage rocket identity for mission physics. */
export function resolveMissionRocketId(
  cloneSource: string | null | undefined,
  selectedId: string | null | undefined,
  defaultRocketId: string | null | undefined,
): string | null {
  return cloneSource || selectedId || defaultRocketId || null
}

// ---------------------------------------------------------------------------
// Stage 2.6 / 2.7 authored config → reference-input mappers
// ---------------------------------------------------------------------------
// The immutable reference identity includes the authored environment and
// limits, using the same defaults as their pages. No reachability verdict is
// inferred from these values here.

/** ISA sea-level reference temperature (°C) — Page 2.6's `surface_temp_c` baseline. */
const ISA_SURFACE_TEMP_C = 15.0
/** ISA sea-level reference pressure (hPa) — Page 2.6's `surface_pressure_hpa` baseline. */
const ISA_SURFACE_PRESSURE_HPA = 1013.25
function finiteOr(v: unknown, fallback: number): number {
  return typeof v === 'number' && Number.isFinite(v) ? v : fallback
}

/**
 * Stage 2.7 `MissionConstraintsConfig` → hashed reference provenance.
 * An authored zero remains zero ("disabled"); no hidden screening threshold is
 * substituted.
 */
export function missionConstraintsFromDraft(
  raw: Record<string, unknown> | null | undefined,
): MissionConstraintsDTO {
  const d = SIMULATION_SCENARIO_CONSTRAINTS_DEFAULTS
  const c = (raw ?? {}) as Record<string, unknown>
  const geo = (c.geofence ?? {}) as Record<string, unknown>
  return {
    max_q_pa: finiteOr(c.max_q_pa, d.max_q_pa),
    max_g: finiteOr(c.maxG, d.maxG),
    geofence_radius_m:
      finiteOr(geo.max_range_km, d.geofence.max_range_km) * 1000,
  }
}

/**
 * Stage 2.6 `MissionEnvironmentConfig` → reference-generation input.
 * `MissionEnvironmentDTO`. Explicit field map (Rule #14):
 *   surface_temp_c              → temperature_offset_K (T − 15 °C ISA ref)
 *   surface_pressure_hpa + temp → density_factor       (ρ/ρ_ISA, ideal gas)
 *   humidityPct + temp + press  → density_factor       (× f_h, humid air lighter)
 *   windLayers (surface)        → wind_ned             (lowest layer → NED)
 *
 * The isa/custom TOGGLE gates the thermodynamic surface conditions (temp /
 * pressure / humidity): in ISA mode they are the reference display only, so the
 * generator uses the dry ISA baseline (offset 0, factor 1) — mirroring the run
 * gating in `useSimStore` so the generated reference and the 6-DOF run agree on
 * the same air (Rule #31 invariant). Wind is NOT gated (separate Wind-profile
 * section, always applied). ISA defaults / ISA mode ⇒ (offset 0, factor 1) so
 * an untouched page is bit-exact (Rule #20).
 *
 * @req SR-MIS-015
 */
export function missionEnvironmentFromDraft(
  raw: Record<string, unknown> | null | undefined,
): MissionEnvironmentDTO {
  const d = SIMULATION_SCENARIO_ENVIRONMENT_DEFAULTS
  const e = (raw ?? {}) as Record<string, unknown>
  const atmosphereProfileId =
    typeof e.atmosphereProfileId === 'string' &&
    e.atmosphereProfileId.trim().length > 0
      ? e.atmosphereProfileId.trim()
      : typeof e.atmosphere_profile_id === 'string' &&
          e.atmosphere_profile_id.trim().length > 0
        ? e.atmosphere_profile_id.trim()
        : null
  const isCustom = e.atmosphere === 'custom'
  const surface_temp_c = isCustom
    ? finiteOr(e.surface_temp_c, d.surface_temp_c)
    : ISA_SURFACE_TEMP_C
  const surface_pressure_hpa = isCustom
    ? finiteOr(e.surface_pressure_hpa, d.surface_pressure_hpa)
    : ISA_SURFACE_PRESSURE_HPA
  // Dry (0 %) in ISA mode or when unauthored, so f_h = 1 (matches the run's
  // null → server f_h = 1; the page default 50 % only applies in custom mode).
  const humidityPct = isCustom ? finiteOr(e.humidityPct, 0) : 0
  // `windLayers: []` is an authored no-wind profile, not a request to revive
  // the Page-2.7 smart defaults.  Keep the legacy defaults only for an
  // unvisited/old draft where the field is genuinely absent.  This is a
  // presence check, never a truthiness check (Rule #15/#20/#41).
  const layers: readonly unknown[] = Array.isArray(e.windLayers)
    ? e.windLayers
    : d.windLayers
  return {
    wind_ned: surfaceWindToNed(layers),
    density_factor:
      isaDensityRatio(surface_pressure_hpa, surface_temp_c) *
      humidityDensityFactor(humidityPct, surface_temp_c, surface_pressure_hpa),
    temperature_offset_K: surface_temp_c - ISA_SURFACE_TEMP_C,
    ...(atmosphereProfileId !== null
      ? { atmosphere_profile_id: atmosphereProfileId }
      : {}),
  }
}

/**
 * Relative-humidity density factor f_h = ρ_humid/ρ_dry = 1 − 0.378·e/P, where
 * e = (RH/100)·e_s and e_s is the Magnus saturation vapour pressure at the
 * surface temperature (°C, hPa). Humid air is lighter (water 18.0 g/mol < dry
 * air 29.0 g/mol). MIRRORS `presets._humidity_density_factor` (Rule #14 / #23)
 * so this Page 2.9 preview density_factor and the 6-DOF run agree exactly.
 * RH ≤ 0 (dry / ISA mode) ⇒ 1.0; a degenerate factor falls back to 1.0 (the
 * server is the fail-loud authority — Rule #13 — and the wire bound [0,100]
 * keeps f_h ≳ 0.95 for valid inputs).
 */
function humidityDensityFactor(
  humidity_pct: number,
  temp_c: number,
  pressure_hpa: number,
): number {
  if (!(humidity_pct > 0) || !(pressure_hpa > 0) || !(temp_c + 237.3 > 0)) return 1.0
  const e_s = 6.1078 * Math.pow(10, (7.5 * temp_c) / (temp_c + 237.3))
  const e = (humidity_pct / 100) * e_s
  const factor = 1 - 0.378 * (e / pressure_hpa)
  return factor > 0 ? factor : 1.0
}

/**
 * Lowest-altitude wind layer → constant NED wind vector. The solve endpoint
 * models a single steady wind (not the full altitude profile), so we reduce to
 * the surface layer. Convention MIRRORS `windLayersToProfile` (useSimStore.ts,
 * SR-AER-WIND-001): `heading_deg` is the compass direction the wind blows FROM,
 * so the NED velocity (where the air moves TO) is
 *   N = −speed·cos(heading),  E = −speed·sin(heading),  D = 0.
 * Reads layers defensively (the draft persists them as an opaque dict).
 */
function surfaceWindToNed(layers: readonly unknown[]): [number, number, number] {
  if (layers.length === 0) return [0, 0, 0]
  const asRec = (x: unknown): Record<string, unknown> =>
    (x && typeof x === 'object' ? x : {}) as Record<string, unknown>
  let surface = asRec(layers[0])
  for (const l of layers) {
    const lr = asRec(l)
    if (finiteOr(lr.altitude_m, Infinity) < finiteOr(surface.altitude_m, Infinity)) {
      surface = lr
    }
  }
  const speed = finiteOr(surface.speed_mps, 0)
  const heading = finiteOr(surface.heading_deg, 0) * D2R
  return [-speed * Math.cos(heading), -speed * Math.sin(heading), 0]
}

/**
 * Surface (pressure, temperature) → ISA density ratio ρ/ρ_ISA via the ideal-gas
 * law (ρ ∝ P / T — the specific gas constant cancels in the ratio). The ISA
 * reference uses the SAME formula, so the page defaults (1013.25 hPa, 15 °C) map
 * to EXACTLY 1.0 — an unmodified Environment page leaves generation bit-exact
 * (Rule #20), and any operator deviation is reflected honestly (Rule #36).
 */
function isaDensityRatio(pressure_hpa: number, temp_c: number): number {
  const T_K = temp_c + 273.15
  if (!(T_K > 0)) return 1.0
  const ISA_T_K = ISA_SURFACE_TEMP_C + 273.15
  return (pressure_hpa / T_K) / (ISA_SURFACE_PRESSURE_HPA / ISA_T_K)
}

function missionTypeForDraft(t: SimulationScenarioDraft['missionType']): MissionTypeName {
  switch (t) {
    case 'ballistic':       return 'ballistic'
    case 'glide':           return 'glide'
    case 'cruise':          return 'cruise'
    case 'intercept':       return 'intercept'
    case 'data-collection': return 'data_collection'
    default:                 return 'ballistic'
  }
}

function targetFromDraft(draft: SimulationScenarioDraft): TargetSpecDTO | null {
  const t = draft.target
  if (!t) return null
  if (t.type === 'stationary') {
    const s = t as StationaryTargetSpec
    return {
      kind: 'stationary',
      lat_rad: s.lat_deg * D2R,
      lon_rad: s.lon_deg * D2R,
      alt_m: s.alt_m,
      cep_required_m: s.cep_m,
      facility: s.facility,
    }
  }
  if (t.type === 'moving') {
    const m = t as MovingTargetSpec
    return {
      kind: 'moving',
      init_lat_rad: m.initial_lat_deg * D2R,
      init_lon_rad: m.initial_lon_deg * D2R,
      init_alt_m: m.initial_alt_m,
      speed_mps: m.speed_mps,
      heading_rad: m.heading_deg * D2R,
      maneuverability_g: m.maneuverability_g,
      vehicle: m.vehicle,
    }
  }
  if (t.type === 'area') {
    const a = t as AreaTargetSpec
    return { kind: 'area', shape: a.shape, geometry: a.geometry }
  }
  if (t.type === 'none') {
    const n = t as NoneTargetSpec
    return {
      kind: 'data_collection',
      test_kind: dataCollectionKindFor(n.testKind),
      measurement_goals: n.measurementGoals,
    }
  }
  return null
}

function dataCollectionKindFor(k: NoneTargetSpec['testKind']): DataCollectionKindName {
  switch (k) {
    case 'boost':         return 'boost'
    case 'full-envelope': return 'full_envelope'
    case 'endurance':     return 'endurance'
    default:               return 'full_envelope'
  }
}
