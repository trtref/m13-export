// SPDX-License-Identifier: Apache-2.0
//
// J-GNC-LIVELAB-PHYSICS-PARITY (2026-06-29) — vitest cases pinning the
// trajectory-shaping physics cluster the shared composer now projects so the
// GNC Live-Lab reference + cyan builders fly the SAME rocket through the SAME
// air as Stage 4 Verify (`useSimStore.startMockRun`).
//
// ## Founding gap
//
// Pre-fix `buildSharedRunContext` carried ONLY geometry / mass / launch /
// target. The Live-Lab reference + cyan builders therefore dropped the whole
// environment / aero / thermal / propulsion cluster that Stage 4 forwards, so
// the operator tuned + signed the GNC against a trajectory that ignored the
// authored wind, CA multiplier, high-Mach corrections, ablation TPS, spin, and
// liquid/hybrid propulsion — a Stage-4 divergence (F100/F101 on the TS layer)
// even though the Lab's own reference↔cyan delta stayed internally consistent.
//
// These cases pin: (1) Rule #20 bit-exact server-default fallbacks for an
// untouched draft, (2) every authored field reaching the context, (3) the
// meteorological-FROM → NED-TOWARDS wind transform, (4) the custom-atmosphere
// master-switch gating, (5) Rule #99 propulsion input-influence.
//
// @req SR-RUN-WIRE-001 SR-AER-WIND-001 Rule #20 Rule #23 Rule #99
import { describe, expect, it } from 'vitest'

import { buildSharedRunContext } from '../buildSharedRunContext'
import {
  buildDefaultAerodynamics,
  freshVehicleDraft,
  makeFreshStage,
  type AerodynamicsSpec,
  type ThermalSpec,
} from '@/types/vehicle'
import { freshSimulationScenarioDraft, freshSimulationScenarioEnvironment } from '@/types/simulationScenario'
import { LIQUID_DEFAULTS, type StagePreviewInput } from '@/api/propulsionPreview'

function baseInputs() {
  return {
    vehicleDraft: freshVehicleDraft(),
    signedVehicleId: null,
    missionDraft: freshSimulationScenarioDraft(),
  }
}

describe('buildSharedRunContext — trajectory-physics cluster (J-GNC-LIVELAB-PHYSICS-PARITY)', () => {
  it('emits the server Pydantic-default scalars + null/empty channels for an untouched draft (Rule #20 bit-exact)', () => {
    const ctx = buildSharedRunContext(baseInputs())
    // Aero scalars — identical to `useSimStore.startMockRun`'s `?? default`.
    expect(ctx.enable_high_mach_corrections).toBe(true)
    expect(ctx.high_mach_cone_half_angle_deg).toBe(12.0)
    expect(ctx.stabilization_mode).toBe('fin')
    expect(ctx.initial_spin_rate_rad_s).toBe(0.0)
    expect(ctx.spin_body_diameter_m).toBe(0.127)
    expect(ctx.spin_magnus_coefficient).toBe(0.3)
    expect(ctx.spin_rolling_damping_coefficient).toBe(-0.001)
    expect(ctx.reference_diameter_m).toBeNull()
    expect(ctx.reference_area_m2).toBeNull()
    expect(ctx.ca_angle_policy).toBeNull()
    expect(ctx.ca_multiplier).toBe(1.0)
    // Thermal scalars.
    expect(ctx.enable_ablation).toBe(false)
    expect(ctx.ablation_material).toBe('carbon-carbon')
    expect(ctx.tps_thickness_mm).toBe(5.0)
    expect(ctx.nose_radius_m).toBe(0.05)
    // Object channels stay null; wind is empty; surface conditions null.
    expect(ctx.aero_override).toBeNull()
    expect(ctx.aero_table_overrides).toBeNull()
    expect(ctx.aero_damping_units).toBeNull()
    expect(ctx.propulsion_override).toBeNull()
    expect(ctx.wind_profile).toEqual([])
    expect(ctx.surface_temperature_c).toBeNull()
    expect(ctx.surface_pressure_hpa).toBeNull()
    expect(ctx.humidity_pct).toBeNull()
  })

  it('forwards authored aerodynamics scalars (Page 1.7)', () => {
    const aero: AerodynamicsSpec = {
      preset: 'tactical-tail',
      csvFilename: null,
      csvGrid: null,
      aeroTableOverrides: null,
      referenceDiameterM: 0.222,
      referenceAreaM2: 0.123,
      caAnglePolicy: 'pitch_plane_alpha',
      caMultiplier: 1.35,
      enableHighMachCorrections: true,
      highMachConeHalfAngleDeg: 18,
      stabilizationMode: 'spin',
      initialSpinRateRadS: 42,
      spinBodyDiameterM: 0.2,
      spinMagnusCoefficient: 0.5,
      spinRollingDampingCoefficient: -0.003,
    }
    const i = baseInputs()
    i.vehicleDraft.aerodynamics = aero
    const ctx = buildSharedRunContext(i)
    expect(ctx.reference_diameter_m).toBe(0.222)
    expect(ctx.reference_area_m2).toBe(0.123)
    expect(ctx.ca_angle_policy).toBe('pitch_plane_alpha')
    expect(ctx.ca_multiplier).toBe(1.35)
    expect(ctx.enable_high_mach_corrections).toBe(true)
    expect(ctx.high_mach_cone_half_angle_deg).toBe(18)
    expect(ctx.stabilization_mode).toBe('spin')
    expect(ctx.initial_spin_rate_rad_s).toBe(42)
    expect(ctx.spin_body_diameter_m).toBe(0.2)
    expect(ctx.spin_magnus_coefficient).toBe(0.5)
    expect(ctx.spin_rolling_damping_coefficient).toBe(-0.003)
  })

  it('repackages an authored CSV grid → aero_override (camel→snake, Page 1.7 upload)', () => {
    const aero: AerodynamicsSpec = {
      preset: 'custom-csv',
      csvFilename: 'amraam.csv',
      csvGrid: {
        machAxis: [0.5, 1.0],
        alphaAxisDeg: [0, 5],
        ca: [
          [0.3, 0.32],
          [0.31, 0.33],
        ],
        cn: [
          [0, 1],
          [0, 1.1],
        ],
        cm: [
          [0, -0.1],
          [0, -0.11],
        ],
      },
      aeroTableOverrides: null,
      caMultiplier: 1.0,
      enableHighMachCorrections: false,
      highMachConeHalfAngleDeg: 12,
      stabilizationMode: 'fin',
      initialSpinRateRadS: 0,
      spinBodyDiameterM: 0.127,
      spinMagnusCoefficient: 0.3,
      spinRollingDampingCoefficient: -0.001,
    }
    const i = baseInputs()
    i.vehicleDraft.aerodynamics = aero
    const ctx = buildSharedRunContext(i)
    expect(ctx.enable_high_mach_corrections).toBe(false)
    expect(ctx.aero_override).not.toBeNull()
    expect(ctx.aero_override?.mach_axis).toEqual([0.5, 1.0])
    expect(ctx.aero_override?.alpha_axis_deg).toEqual([0, 5])
    expect(ctx.aero_override?.source_filename).toBe('amraam.csv')
  })

  it('sends per-degree units iff a damping table override is present', () => {
    const i = baseInputs()
    const aero = buildDefaultAerodynamics()
    aero.dampingUnits = 'per_degree'
    aero.aeroTableOverrides = [
      {
        kind: 'damping_coeffs',
        header: ['Mach', 'alpha_deg', 'Cmq', 'Cnq', 'Clp'],
        rows: [[0.5, 0, -8, 0.08, -0.25]],
        sourceFilename: 'damping.authored.csv',
      },
    ]
    i.vehicleDraft.aerodynamics = aero

    expect(buildSharedRunContext(i).aero_damping_units).toBe('per_degree')

    aero.aeroTableOverrides = [
      {
        kind: 'roll_aero',
        header: ['Mach', 'alpha_deg', 'def_roll', 'Cll'],
        rows: [[0.5, 0, 0, 0]],
        sourceFilename: 'roll.authored.csv',
      },
    ]
    expect(buildSharedRunContext(i).aero_damping_units).toBeNull()
  })

  it('forwards authored thermal / TPS ablation (Page 1.8)', () => {
    const thermal: ThermalSpec = {
      enableAblation: true,
      ablationMaterial: 'pica',
      tpsThicknessMm: 12,
      noseRadiusM: 0.08,
    }
    const i = baseInputs()
    i.vehicleDraft.thermal = thermal
    const ctx = buildSharedRunContext(i)
    expect(ctx.enable_ablation).toBe(true)
    expect(ctx.ablation_material).toBe('pica')
    expect(ctx.tps_thickness_mm).toBe(12)
    expect(ctx.nose_radius_m).toBe(0.08)
  })

  it('forwards surface conditions ONLY in custom-atmosphere mode (ISA master-switch → null)', () => {
    const i = baseInputs()
    const env = freshSimulationScenarioEnvironment() // atmosphere 'isa', surface 15 / 1013.25 / 50
    env.surface_temp_c = 40
    env.surface_pressure_hpa = 990
    env.humidityPct = 80
    i.missionDraft.environment = env
    // ISA mode → null even though the draft holds reference values.
    const isaCtx = buildSharedRunContext(i)
    expect(isaCtx.surface_temperature_c).toBeNull()
    expect(isaCtx.surface_pressure_hpa).toBeNull()
    expect(isaCtx.humidity_pct).toBeNull()
    // Custom mode → authored deviations reach the wire.
    env.atmosphere = 'custom'
    i.missionDraft.environment = env
    const customCtx = buildSharedRunContext(i)
    expect(customCtx.surface_temperature_c).toBe(40)
    expect(customCtx.surface_pressure_hpa).toBe(990)
    expect(customCtx.humidity_pct).toBe(80)
  })

  it('transforms wind layers (meteorological FROM-heading → NED TOWARDS vector)', () => {
    const i = baseInputs()
    const env = freshSimulationScenarioEnvironment()
    env.windLayers = [{ altitude_m: 0, speed_mps: 10, heading_deg: 270 }] // wind FROM west
    i.missionDraft.environment = env
    const ctx = buildSharedRunContext(i)
    expect(ctx.wind_profile).toHaveLength(1)
    const node = ctx.wind_profile[0]
    expect(node).toBeDefined()
    // FROM 270° (west) → blows TOWARD the east → +east, ~0 north.
    expect(node!.north_m_s).toBeCloseTo(0, 6)
    expect(node!.east_m_s).toBeCloseTo(10, 6)
    expect(node!.down_m_s).toBe(0)
  })

  it('forwards stage-0 liquid propulsion → propulsion_override; null path stays bit-exact (Rule #99)', () => {
    const liquid: StagePreviewInput = {
      name: 'Sustainer',
      kind: 'liquid',
      dry_mass_kg: 30,
      propellant_mass_kg: 80,
      liquid: { ...LIQUID_DEFAULTS },
    }
    const i = baseInputs()
    const stage = makeFreshStage(1)
    stage.propulsion = liquid
    i.vehicleDraft.stages = [stage]
    const ctx = buildSharedRunContext(i)
    expect(ctx.propulsion_override).not.toBeNull()
    expect(ctx.propulsion_override?.kind).toBe('liquid')

    // No authored propulsion → null (legacy solid CSV path, bit-exact).
    const j = baseInputs()
    const bare = makeFreshStage(1)
    bare.propulsion = null
    j.vehicleDraft.stages = [bare]
    expect(buildSharedRunContext(j).propulsion_override).toBeNull()
  })
})

// J-GNC-LIVELAB-WIRE-GUARD (2026-06-29) — launch longitude surfaced as a real
// drop when `buildCurrentRequest` was registered under the Rule #55 gate: the
// shared composer produced `launch_latitude_deg` (WGS84 gravity) but NOT
// `launch_longitude_deg` (display-only geodetic anchor), so the Live-Lab map
// drew the operator's pad at a default meridian while Stage 4 placed it
// correctly. The composer now mirrors latitude; both builders forward it.
describe('buildSharedRunContext — launch longitude (J-GNC-LIVELAB-WIRE-GUARD)', () => {
  it('produces launch_longitude_deg from the launch site (mirrors latitude)', () => {
    const i = baseInputs()
    i.missionDraft.launchSite = {
      country: 'SA',
      siteName: 'Riyadh pad',
      lat_deg: 24.71,
      lon_deg: 46.68,
      alt_m: 612,
    }
    const ctx = buildSharedRunContext(i)
    expect(ctx.launch_latitude_deg).toBeCloseTo(24.71)
    expect(ctx.launch_longitude_deg).toBeCloseTo(46.68)
  })

  it('null launch_longitude_deg when no launch site is authored (bit-exact omit)', () => {
    const ctx = buildSharedRunContext(baseInputs())
    expect(ctx.launch_longitude_deg).toBeNull()
  })

  it('null-guards a non-finite lon_deg (corrupt cached draft cannot reach the wire)', () => {
    const i = baseInputs()
    i.missionDraft.launchSite = {
      country: 'SA',
      siteName: 'bad',
      lat_deg: 24.71,
      lon_deg: Number.NaN,
      alt_m: 0,
    }
    expect(buildSharedRunContext(i).launch_longitude_deg).toBeNull()
  })
})
