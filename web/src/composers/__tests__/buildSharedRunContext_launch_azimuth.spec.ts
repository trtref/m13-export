import { describe, expect, it } from 'vitest'

import { buildSharedRunContext } from '../buildSharedRunContext'
import { freshSimulationScenarioDraft } from '@/types/simulationScenario'
import { freshVehicleDraft } from '@/types/vehicle'

describe('buildSharedRunContext — launch azimuth authority', () => {
  it.each([
    ['manual', 247],
    ['target', undefined],
  ] as const)('%s mode forwards the correct explicit override', (mode, expected) => {
    const missionDraft = freshSimulationScenarioDraft()
    missionDraft.launchSetup = {
      elevation_deg: 60,
      azimuth_mode: mode,
      azimuth_deg: 247,
      window_start: null,
      window_end: null,
    }
    const ctx = buildSharedRunContext({
      vehicleDraft: freshVehicleDraft(),
      signedVehicleId: null,
      missionDraft,
    })
    expect(ctx.launch_heading_deg).toBe(expected)
  })

  it('compiles firing azimuth minus aiming offset exactly once', () => {
    const missionDraft = freshSimulationScenarioDraft()
    missionDraft.launchSetup = {
      elevation_deg: 70,
      azimuth_mode: 'manual',
      azimuth_deg: 67.29016577,
      aiming_azimuth_offset_deg: 0.202296,
      window_start: null,
      window_end: null,
    }
    const ctx = buildSharedRunContext({
      vehicleDraft: freshVehicleDraft(),
      signedVehicleId: null,
      missionDraft,
    })
    expect(ctx.launch_heading_deg).toBeCloseTo(67.08786977, 10)
  })
})
