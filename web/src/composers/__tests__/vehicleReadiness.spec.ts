// SPDX-License-Identifier: Apache-2.0
//
// F5 — unit guard for the Page 1.9 readiness checklist. Locks the per-stage
// multi-stage logic (J-R7.11.0) + the BLOCKING subset that mirrors the
// backend sign gate (`vehicles.py::_check_completeness`, Rule #3).
//
// @req SR-DSN-MULTISTAGE-WIRE-002 SR-UX-WIZARD-REVIEW-001 Rule #3
import { describe, expect, it } from 'vitest'

import {
  buildVehicleReadinessChecklist,
  buildMissionReadinessChecklist,
  summarizeReadiness,
} from '../vehicleReadiness'
import type { ReadinessRow } from '../vehicleReadiness'
import {
  AERO_PRESETS,
  freshVehicleDraft,
  makeFreshStage,
} from '@/types/vehicle'
import type {
  AerodynamicsSpec,
  MassPropertiesSpec,
  StagePropulsionSpec,
  StageSpec,
  ThermalSpec,
  VehicleDraft,
} from '@/types/vehicle'
import { freshLaunchModeSpec, freshSimulationScenarioDraft } from '@/types/simulationScenario'
import type { SimulationScenarioDraft } from '@/types/simulationScenario'

function massProps(): MassPropertiesSpec {
  return {
    wet: { mass_kg: 12, cg_x_m: 0.6, inertia_kgm2: [0.02, 1.1, 1.1] },
    dry: { mass_kg: 10, cg_x_m: 0.55, inertia_kgm2: [0.02, 1.0, 1.0] },
  }
}

function aeroSpec(): AerodynamicsSpec {
  return {
    preset: AERO_PRESETS[0],
    csvFilename: null,
    csvGrid: null,
    aeroTableOverrides: null,
    caMultiplier: 1.15,
    enableHighMachCorrections: false,
    highMachConeHalfAngleDeg: 12,
    stabilizationMode: 'fin',
    initialSpinRateRadS: 0,
    spinBodyDiameterM: 0.155,
    spinMagnusCoefficient: 0.3,
    spinRollingDampingCoefficient: -0.001,
  }
}

function thermalSpec(): ThermalSpec {
  return {
    enableAblation: true,
    ablationMaterial: 'carbon-carbon',
    tpsThicknessMm: 8,
    noseRadiusM: 0.05,
  }
}

function catalogStage(
  index: number,
  dry: number,
  propellant: number,
): StageSpec {
  const s = makeFreshStage(index)
  const propulsion: StagePropulsionSpec = {
    name: s.name,
    kind: 'solid',
    dry_mass_kg: dry,
    propellant_mass_kg: propellant,
    solid: { nominal_thrust_N: 7600 + index, isp_s: 248, burn_time_s: 5 },
  }
  s.propulsion = propulsion
  s.massProperties = null
  return s
}

function completeSingleStage(): VehicleDraft {
  const d = freshVehicleDraft()
  d.name = 'X'
  d.family = 'single_stage_tactical'
  d.missionClass = 'single-stage'
  d.frame = {
    length_m: 1.5,
    diameter_m: 0.155,
    finenessRatio: 9.68,
    wallThicknessMm: 3,
  }
  d.stages = [catalogStage(1, 10, 2)]
  d.massProperties = massProps()
  d.aerodynamics = aeroSpec()
  d.thermal = thermalSpec()
  return d
}

describe('buildVehicleReadinessChecklist (F5)', () => {
  it('single-stage: identity and all physical-authority rows are blocking and ok', () => {
    const rows = buildVehicleReadinessChecklist(completeSingleStage(), true)
    expect(rows).toHaveLength(10)
    expect(rows.every((r) => r.blocking)).toBe(true)
    expect(rows.every((r) => r.ok)).toBe(true)
    expect(rows.map((r) => r.labelKey)).toEqual([
      'reviewBody.readinessRows.nameSet',
      'reviewBody.readinessRows.familyChosen',
      'reviewBody.readinessRows.missionClassChosen',
      'reviewBody.readinessRows.frameDefined',
      'reviewBody.readinessRows.atLeastOneStage',
      'reviewBody.readinessRows.stageCanardGeometryComplete',
      'reviewBody.readinessRows.stagePropulsionAuthored',
      'reviewBody.readinessRows.stageMassAuthored',
      'reviewBody.readinessRows.stageAeroPresetSelected',
      'reviewBody.readinessRows.stageTpsConfigured',
    ])
  })

  it('flags missing base fields on an empty draft', () => {
    const rows = buildVehicleReadinessChecklist(freshVehicleDraft(), false)
    expect(rows).toHaveLength(5)
    expect(rows.find((r) => r.label === 'Name set')?.ok).toBe(false)
    expect(rows.find((r) => r.label === 'Family chosen')?.ok).toBe(false)
    expect(rows.find((r) => r.label === 'At least one stage')?.ok).toBe(false)
  })

  it('multi-stage: appends canard invariant plus 4 authoring rows per stage', () => {
    const d = completeSingleStage()
    d.missionClass = 'two-stage'
    d.stages = [makeFreshStage(1), makeFreshStage(2)]
    const rows = buildVehicleReadinessChecklist(d, true)
    // base 5 + 2 canard-invariant rows + 2 stages x 4 = 15.
    expect(rows).toHaveLength(15)
    const blocking = rows.slice(5).filter((r) => r.blocking)
    expect(blocking).toHaveLength(10)
    const propulsionBlocking = blocking.filter((r) =>
      r.label.includes('propulsion authored'),
    )
    expect(propulsionBlocking.map((r) => r.labelKey)).toEqual([
      'reviewBody.readinessRows.stagePropulsionAuthored',
      'reviewBody.readinessRows.stagePropulsionAuthored',
    ])
    expect(propulsionBlocking.map((r) => r.labelParams)).toEqual([
      { stage: 'Booster' },
      { stage: 'Sustainer' },
    ])
  })

  it('blocks a canard stage whose geometry is absent', () => {
    const d = completeSingleStage()
    d.stages[0]!.finLocation = 'canard'
    d.stages[0]!.canardGeom = null
    const row = buildVehicleReadinessChecklist(d, true).find(
      (candidate) =>
        candidate.labelKey ===
        'reviewBody.readinessRows.stageCanardGeometryComplete',
    )
    expect(row).toMatchObject({ ok: false, blocking: true })
  })

  it('multi-stage: propulsion row is NOT ok when stages are unauthored (J-R7.11.0)', () => {
    // hasAuthoredStages=false ⇒ a sustainer on the SOLID_DEFAULTS sentinel.
    // The checkmark must NOT light — the exact regression this row guards.
    const d = completeSingleStage()
    d.missionClass = 'two-stage'
    d.stages = [makeFreshStage(1), makeFreshStage(2)]
    const prop = buildVehicleReadinessChecklist(d, false).filter((r) =>
      r.label.includes('propulsion authored'),
    )
    expect(prop).toHaveLength(2)
    expect(prop.every((r) => r.ok === false)).toBe(true)
  })

  it('multi-stage mass/aero/TPS rows are blocking authority inputs', () => {
    const d = completeSingleStage()
    d.missionClass = 'two-stage'
    d.aerodynamics = null
    d.thermal = null
    const s2 = makeFreshStage(2)
    s2.massProperties = massProps() // authored
    s2.aerodynamics = null // not selected
    d.stages = [makeFreshStage(1), s2]
    const rows = buildVehicleReadinessChecklist(d, true)
    const massRow = rows.find((r) => r.label === 'Sustainer mass authored')
    expect(massRow?.blocking).toBe(true)
    // A scratch multi-stage also needs propulsion mass authority.
    expect(massRow?.ok).toBe(false)
    const aeroRow = rows.find(
      (r) => r.label === 'Sustainer aero preset selected',
    )
    expect(aeroRow?.blocking).toBe(true)
    expect(aeroRow?.ok).toBe(false)
  })

  it('multi-stage clone: sealed catalog propulsion mass satisfies blocking mass rows', () => {
    const d = completeSingleStage()
    d.source = 'clone'
    d.cloneSource = 'rocket_canard_warhead_ph2_n'
    // J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — direct cloneSource
    // assignment bypasses `useVehicleStore.update()` legacy backfill;
    // pair the write with the lineage so `hasLineagePhysicsBacking`
    // reads honest catalog backing.
    d.physicsLineage = {
      kind: 'library-clone',
      representativeId: 'rocket_canard_warhead_ph2_n',
      recordedAt: '2026-06-22T00:00:00Z',
    }
    d.missionClass = 'two-stage'
    d.stages = [catalogStage(1, 350, 400), catalogStage(2, 140, 90)]

    const rows = buildVehicleReadinessChecklist(d, true)
    expect(rows.find((r) => r.label === 'Booster mass authored')?.ok).toBe(true)
    expect(rows.find((r) => r.label === 'Sustainer mass authored')?.ok).toBe(
      true,
    )
    expect(d.stages.every((s) => s.massProperties === null)).toBe(true)
  })

  it('passive coast stage is propulsion-ready and mass-ready with zero propellant', () => {
    const d = completeSingleStage()
    d.missionClass = 'two-stage'
    const booster = catalogStage(1, 199.584, 422.979)
    const warhead = makeFreshStage(2)
    warhead.name = 'warhead'
    warhead.role = 'coast'
    warhead.propulsion = {
      name: 'warhead',
      kind: 'coast',
      dry_mass_kg: 107.217,
      propellant_mass_kg: 0,
    }
    warhead.massProperties = {
      wet: {
        mass_kg: 107.217,
        cg_x_m: 1.058,
        inertia_kgm2: [1.827, 13.738, 13.738],
      },
      dry: {
        mass_kg: 107.217,
        cg_x_m: 1.058,
        inertia_kgm2: [1.827, 13.738, 13.738],
      },
    }
    d.stages = [booster, warhead]

    const rows = buildVehicleReadinessChecklist(d, true)
    expect(
      rows.find((row) => row.label === 'warhead propulsion authored')?.ok,
    ).toBe(true)
    expect(rows.find((row) => row.label === 'warhead mass authored')?.ok).toBe(
      true,
    )
  })
})

// ---------------------------------------------------------------------------
// GAP 7/8/23 — the Page 1.7 readiness checklist must tell the truth about
// what the operator did and what the server will accept:
//   * per-stage aero / TPS rows honour rocket-level INHERITANCE (a null
//     per-stage blob inherits `draft.aerodynamics` / `draft.thermal`, the
//     same fallback the run wire + presets.py per-stage swap use), so
//     authoring aero on the booster no longer lights ✗ on every stage that
//     inherits it.
//   * the "mass authored" row is green IFF the server has a valid
//     `mass_dry_kg` — i.e. `propulsion.dry_mass_kg > 0` — so it can no
//     longer be ✓ while `/api/runs` 400s the same stage.
// ---------------------------------------------------------------------------
describe('buildVehicleReadinessChecklist — GAP 7/8/23 (inheritance + mass↔server)', () => {
  function twoStage(): VehicleDraft {
    const d = completeSingleStage()
    d.missionClass = 'two-stage'
    d.stages = [makeFreshStage(1), makeFreshStage(2)]
    return d
  }

  it('aero: a null per-stage blob inherits rocket-level aero (both rows ok)', () => {
    const d = twoStage()
    d.aerodynamics = aeroSpec() // rocket-level → inherited by every stage
    expect(d.stages.every((s) => s.aerodynamics == null)).toBe(true)
    const aeroRows = buildVehicleReadinessChecklist(d, true).filter((r) =>
      r.label.includes('aero preset selected'),
    )
    expect(aeroRows).toHaveLength(2)
    expect(aeroRows.every((r) => r.ok)).toBe(true)
  })

  it('TPS: a null per-stage blob inherits rocket-level thermal (both rows ok)', () => {
    const d = twoStage()
    d.thermal = thermalSpec()
    expect(d.stages.every((s) => s.thermal == null)).toBe(true)
    const tpsRows = buildVehicleReadinessChecklist(d, true).filter((r) =>
      r.label.includes('TPS configured'),
    )
    expect(tpsRows).toHaveLength(2)
    expect(tpsRows.every((r) => r.ok)).toBe(true)
  })

  it('aero/TPS stay ✗ only when BOTH per-stage AND rocket-level are null (engine default)', () => {
    const d = twoStage()
    d.aerodynamics = null
    d.thermal = null
    const rows = buildVehicleReadinessChecklist(d, true)
    expect(
      rows
        .filter((r) => r.label.includes('aero preset selected'))
        .every((r) => !r.ok),
    ).toBe(true)
    expect(
      rows
        .filter((r) => r.label.includes('TPS configured'))
        .every((r) => !r.ok),
    ).toBe(true)
  })

  it('booster-authored aero (also writes rocket-level) lights the inheriting sustainer', () => {
    // usePerStageAuthoring writes BOTH stages[0] AND the rocket-level block
    // when the operator edits the booster (idx 0); the sustainer inherits it.
    const d = twoStage()
    d.aerodynamics = aeroSpec()
    d.stages[0].aerodynamics = aeroSpec()
    const rows = buildVehicleReadinessChecklist(d, true)
    expect(
      rows.find((r) => r.label === 'Booster aero preset selected')?.ok,
    ).toBe(true)
    expect(
      rows.find((r) => r.label === 'Sustainer aero preset selected')?.ok,
    ).toBe(true)
  })

  it('mass row is ✗ when massProperties is authored but propulsion mass_dry_kg is non-positive', () => {
    // The server sources `mass_dry_kg` from propulsion.dry_mass_kg and 400s
    // when it is missing / <= 0 — authored CG/inertia must NOT green-light it.
    const d = twoStage()
    const s2 = d.stages[1]
    s2.massProperties = massProps()
    s2.propulsion = { ...s2.propulsion!, dry_mass_kg: 0 }
    const massRow = buildVehicleReadinessChecklist(d, true).find(
      (r) => r.label === 'Sustainer mass authored',
    )
    expect(massRow?.blocking).toBe(true)
    expect(massRow?.ok).toBe(false)
  })

  it('mass row is ✓ when massProperties AND propulsion dry mass are both valid', () => {
    const d = twoStage()
    d.stages[1].massProperties = massProps()
    d.stages[1].propulsion = catalogStage(2, 50, 20).propulsion
    expect(
      buildVehicleReadinessChecklist(d, true).find(
        (r) => r.label === 'Sustainer mass authored',
      )?.ok,
    ).toBe(true)
  })
})

// ---------------------------------------------------------------------------
// Finding B (Rule #11 doc-drift closure) — the Stage 2.10 checklist must mirror
// `missions.py::_check_completeness` EXACTLY, including the regime↔target
// consistency invariant (J-R7.52), not just the 3 null-checks.
// ---------------------------------------------------------------------------
function consistentMission(): SimulationScenarioDraft {
  const d = freshSimulationScenarioDraft()
  d.missionType = 'data-collection'
  d.launchSite = {
    country: null,
    siteName: 'X',
    lat_deg: 24,
    lon_deg: 47,
    alt_m: 14,
  }
  d.targetType = 'none' // data-collection ⟺ none (compatible)
  const launchMode = freshLaunchModeSpec()
  launchMode.launcher_type = 'free_body'
  d.launchMode = launchMode
  return d
}

describe('buildMissionReadinessChecklist (Finding B)', () => {
  it('empty draft: 3 blocking null-checks, no variant payload yet', () => {
    const rows = buildMissionReadinessChecklist(freshSimulationScenarioDraft())
    expect(rows).toHaveLength(3)
    expect(rows.every((r) => r.blocking)).toBe(true)
    expect(rows.every((r) => !r.ok)).toBe(true)
    expect(rows.map((r) => r.labelKey)).toEqual([
      'missionReviewBody.readinessRows.missionTypeChosen',
      'missionReviewBody.readinessRows.launchSiteSet',
      'missionReviewBody.readinessRows.targetTypeChosen',
    ])
    // The consistency row needs BOTH regime + target type set.
    expect(rows.some((r) => r.label === 'Target type valid for mission')).toBe(
      false,
    )
  })

  it('complete + consistent: 4 rows, all ok', () => {
    const rows = buildMissionReadinessChecklist(consistentMission())
    expect(rows).toHaveLength(4)
    expect(rows.every((r) => r.ok)).toBe(true)
    expect(
      rows.find((r) => r.label === 'Target type valid for mission')?.ok,
    ).toBe(true)
    expect(
      rows.find((r) => r.label === 'Target type valid for mission')?.labelKey,
    ).toBe('missionReviewBody.readinessRows.targetTypeValidForMission')
  })

  it('incompatible regime↔target: consistency row blocks (mirrors the server 400)', () => {
    // data-collection requires `none`; a stationary target is the J-R7.52 reject.
    const d = consistentMission()
    d.targetType = 'stationary'
    const rows = buildMissionReadinessChecklist(d)
    const consistency = rows.find(
      (r) => r.label === 'Target type valid for mission',
    )
    expect(consistency?.ok).toBe(false)
    expect(consistency?.blocking).toBe(true)
    // The review banner routes it to blockingMissing → "signing will be rejected".
    const s = summarizeReadiness(rows)
    expect(s.blockingMissing.map((r) => r.label)).toContain(
      'Target type valid for mission',
    )
  })

  it('only regime set (target type null): no consistency row, no double-count', () => {
    const d = freshSimulationScenarioDraft()
    d.missionType = 'ballistic'
    const rows = buildMissionReadinessChecklist(d)
    expect(rows).toHaveLength(3)
    expect(rows.some((r) => r.label === 'Target type valid for mission')).toBe(
      false,
    )
    // The missing target type is reported by the null-check row only (once).
    expect(rows.find((r) => r.label === 'Target type chosen')?.ok).toBe(false)
  })

  it('a selected rail with no owned payload adds a blocking readiness row', () => {
    const d = consistentMission()
    d.launchMode = {
      ...freshLaunchModeSpec(),
      launcher_type: 'rail',
    }
    const row = buildMissionReadinessChecklist(d).find(
      (candidate) =>
        candidate.label === 'Launcher configuration owned by mission',
    )
    expect(row).toMatchObject({ ok: false, blocking: true })
  })
})

describe('summarizeReadiness (F2 — Rule #15 + #16)', () => {
  const rows: ReadinessRow[] = [
    { label: 'Frame defined', ok: false, blocking: true },
    { label: 'At least one stage', ok: true, blocking: true },
    { label: 'Sustainer mass authored', ok: false, blocking: false },
    { label: 'Sustainer TPS configured', ok: false, blocking: false },
  ]

  it('routes a missing blocking row to blockingMissing (server WILL 400)', () => {
    const s = summarizeReadiness(rows)
    expect(s.blockingMissing.map((r) => r.label)).toEqual(['Frame defined'])
  })

  it('routes missing advisory rows to advisoryMissing (engine defaults)', () => {
    const s = summarizeReadiness(rows)
    expect(s.advisoryMissing.map((r) => r.label)).toEqual([
      'Sustainer mass authored',
      'Sustainer TPS configured',
    ])
  })

  it('an ok row never appears in either bucket regardless of blocking', () => {
    const s = summarizeReadiness(rows)
    const all = [...s.blockingMissing, ...s.advisoryMissing].map((r) => r.label)
    expect(all).not.toContain('At least one stage')
  })

  it('a fully-complete checklist yields two empty buckets (no banner)', () => {
    const s = summarizeReadiness(rows.map((r) => ({ ...r, ok: true })))
    expect(s.blockingMissing).toHaveLength(0)
    expect(s.advisoryMissing).toHaveLength(0)
  })

  it('real single-stage complete draft has no blocking gaps', () => {
    const s = summarizeReadiness(
      buildVehicleReadinessChecklist(completeSingleStage(), true),
    )
    expect(s.blockingMissing).toHaveLength(0)
    expect(s.advisoryMissing).toHaveLength(0)
  })

  it('real empty draft surfaces blocking gaps the server would reject', () => {
    const s = summarizeReadiness(
      buildVehicleReadinessChecklist(freshVehicleDraft(), false),
    )
    // name/family/missionClass/frame/stages — all blocking, all missing.
    expect(s.blockingMissing.length).toBeGreaterThan(0)
    expect(s.blockingMissing.every((r) => r.blocking)).toBe(true)
  })
})
