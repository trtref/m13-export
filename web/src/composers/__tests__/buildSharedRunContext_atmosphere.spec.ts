// SPDX-License-Identifier: Apache-2.0
//
// J-ENV-MSIS Phase 5E — the shared composer resolves the empirical-
// atmosphere climatology id so the GNC Live-Lab reference + cyan builders
// fly through the SAME density column as Stage 4 Verify (Rule #100
// sim-path convergence). Pre-fix only `useSimStore.startMockRun` forwarded
// `atmosphere_profile_id`; the Live Lab silently flew ISA while Stage 4
// flew the operator's MSIS profile.
//
// Pins: (1) an explicit Stage 2.6/catalog selection wins, (2) a null
// selection stays null regardless of latitude so the backend owns the
// default, and (3) the resolve is deterministic (Rule #20).
//
// @req SR-RUN-WIRE-001 Rule #20 Rule #23 Rule #100
import { describe, expect, it } from 'vitest'

import { buildSharedRunContext } from '../buildSharedRunContext'
import { freshVehicleDraft } from '@/types/vehicle'
import { freshSimulationScenarioDraft, freshSimulationScenarioEnvironment } from '@/types/simulationScenario'

function baseInputs() {
  return {
    vehicleDraft: freshVehicleDraft(),
    signedVehicleId: null,
    missionDraft: freshSimulationScenarioDraft(),
  }
}

describe('buildSharedRunContext — atmosphere_profile_id (J-ENV-MSIS Phase 5E)', () => {
  it('untouched draft preserves backend-owned null authority', () => {
    const ctx = buildSharedRunContext(baseInputs())
    expect(ctx.atmosphere_profile_id).toBeNull()
  })

  it('an explicit Stage 2.6 selection wins over the latitude band', () => {
    const i = baseInputs()
    i.missionDraft.environment = {
      ...freshSimulationScenarioEnvironment(),
      atmosphereProfileId: 'polar_avg_solaravg',
    } as unknown as typeof i.missionDraft.environment
    // A tropical launch site must NOT override the explicit pick.
    i.missionDraft.launchSite = {
      ...(i.missionDraft.launchSite ?? {}),
      lat_deg: 5,
      lon_deg: 10,
      alt_m: 0,
    } as unknown as typeof i.missionDraft.launchSite
    const ctx = buildSharedRunContext(i)
    expect(ctx.atmosphere_profile_id).toBe('polar_avg_solaravg')
  })

  it('a null selection never changes with launch latitude', () => {
    for (const lat of [5, -12, 45, 72, -65]) {
      const i = baseInputs()
      i.missionDraft.launchSite = {
        ...(i.missionDraft.launchSite ?? {}),
        lat_deg: lat,
        lon_deg: 0,
        alt_m: 0,
      } as unknown as typeof i.missionDraft.launchSite
      const ctx = buildSharedRunContext(i)
      expect(ctx.atmosphere_profile_id, `lat=${lat}`).toBeNull()
    }
  })

  it('deterministic — same inputs, same id (Rule #20)', () => {
    const i = baseInputs()
    const a = buildSharedRunContext(i).atmosphere_profile_id
    const b = buildSharedRunContext(i).atmosphere_profile_id
    expect(a).toBe(b)
  })
})
