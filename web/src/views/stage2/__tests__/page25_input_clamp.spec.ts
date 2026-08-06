// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.77 — Page 2.5 (Target details) input clamp (Rule #31 category 4 +
// Rule #13). A TYPED out-of-range value must be clamped to the Pydantic
// StationaryTargetSpec / MovingTargetSpec bounds (py_glue/m13_py/server/
// missions.py) on input, so the draft is always valid and the
// PATCH /api/simulationScenarios/{id}/draft never 422s (extra="forbid" + ge/le). Before
// this the HTML min/max only constrained the spinner arrows; a keyboard entry
// like lat=999 reached the draft → 422 → useSimulationScenarioStore.flush() swallowed it
// to an invisible serverState='error', surfacing only as a vague sign-time
// failure.
//
// @req SR-GUI-WIRE-001 Rule #13 Rule #14 Rule #31
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

import Page25TargetDetails from '@/views/stage2/Page25TargetDetails.vue'
import { useSimulationScenarioStore } from '@/stores/useSimulationScenarioStore'
import type { MovingTargetSpec, StationaryTargetSpec } from '@/types/simulationScenario'

let wrapper: VueWrapper | null = null

beforeEach(() => {
  setActivePinia(createPinia())
  try {
    localStorage.clear()
  } catch {
    /* jsdom noop */
  }
})

afterEach(() => {
  if (wrapper) {
    wrapper.unmount()
    wrapper = null
  }
})

function mountPage(): VueWrapper {
  wrapper = mount(Page25TargetDetails, {
    global: {
      stubs: {
        WizardFooter: {
          name: 'WizardFooter',
          template: '<div data-testid="footer-stub" />',
          props: ['pages', 'canContinue'],
        },
      },
    },
  })
  return wrapper
}

const STATIONARY: StationaryTargetSpec = {
  type: 'stationary',
  lat_deg: 0,
  lon_deg: 0,
  alt_m: 0,
  facility: '',
  radius_m: 5,
  cep_m: 5,
  tot_s: null,
}

const MOVING: MovingTargetSpec = {
  type: 'moving',
  vehicle: 'aircraft',
  initial_lat_deg: 0,
  initial_lon_deg: 0,
  initial_alt_m: 5000,
  speed_mps: 250,
  heading_deg: 90,
  maneuverability_g: 4,
  maneuver_g: 0,
  maneuver_dir: 'right',
  maneuver_kind: 'constant',
  maneuver_freq_rad_s: 0,
}

async function flush(w: VueWrapper): Promise<void> {
  await w.vm.$nextTick()
  await w.vm.$nextTick()
}

// Stationary input DOM order: lat, lon, alt, facility, radius, cep, tot.
// Moving input DOM order: initial_lat, initial_lon, initial_alt, speed,
// heading, maneuverability, maneuver.

describe('Page 2.5 input clamp (J-R7.77, Rule #31 category 4)', () => {
  it('clamps stationary lat / lon / alt to the Pydantic bounds', async () => {
    const mission = useSimulationScenarioStore()
    mission.update({ targetType: 'stationary', target: { ...STATIONARY } })
    const w = mountPage()
    await flush(w)
    const inputs = w.findAll('input')
    await inputs[0].setValue('999') // lat → 90
    await inputs[1].setValue('-999') // lon → -180
    await inputs[2].setValue('99999') // alt → 20000
    const t = mission.draft.target as StationaryTargetSpec
    expect(t.lat_deg).toBe(90)
    expect(t.lon_deg).toBe(-180)
    expect(t.alt_m).toBe(20_000)
  })

  it('clamps the UPPER bound of radius / cep / tot (was lower-only → 422 on high values)', async () => {
    const mission = useSimulationScenarioStore()
    mission.update({ targetType: 'stationary', target: { ...STATIONARY } })
    const w = mountPage()
    await flush(w)
    const inputs = w.findAll('input')
    await inputs[4].setValue('500000') // radius → 100000
    await inputs[5].setValue('500000') // cep → 100000
    await inputs[6].setValue('99999') // tot → 10000
    const t = mission.draft.target as StationaryTargetSpec
    expect(t.radius_m).toBe(100_000)
    expect(t.cep_m).toBe(100_000)
    expect(t.tot_s).toBe(10_000)
  })

  it('keeps stationary radius and CEP inside the positive signable domain', async () => {
    const mission = useSimulationScenarioStore()
    mission.update({ targetType: 'stationary', target: { ...STATIONARY } })
    const w = mountPage()
    await flush(w)
    const inputs = w.findAll('input')

    await inputs[4].setValue('0')
    await inputs[5].setValue('-5')

    const t = mission.draft.target as StationaryTargetSpec
    expect(t.radius_m).toBe(0.1)
    expect(t.cep_m).toBe(0.1)
    expect(inputs[4].attributes('min')).toBe('0.1')
    expect(inputs[5].attributes('min')).toBe('0.1')
  })

  it('truncates facility to the 120-char Pydantic max_length', async () => {
    const mission = useSimulationScenarioStore()
    mission.update({ targetType: 'stationary', target: { ...STATIONARY } })
    const w = mountPage()
    await flush(w)
    await w.findAll('input')[3].setValue('x'.repeat(200))
    const t = mission.draft.target as StationaryTargetSpec
    expect(t.facility.length).toBe(120)
  })

  it('clamps moving initial_lat + speed to their Pydantic bounds (speed le=2000)', async () => {
    const mission = useSimulationScenarioStore()
    mission.update({ targetType: 'moving', target: { ...MOVING } })
    const w = mountPage()
    await flush(w)
    const inputs = w.findAll('input')
    await inputs[0].setValue('123') // initial_lat → 90
    await inputs[3].setValue('9999') // speed → 2000
    const t = mission.draft.target as MovingTargetSpec
    expect(t.initial_lat_deg).toBe(90)
    expect(t.speed_mps).toBe(2_000)
  })

  it('leaves an in-range value untouched (clamp is a guard, not a transform)', async () => {
    const mission = useSimulationScenarioStore()
    mission.update({ targetType: 'stationary', target: { ...STATIONARY } })
    const w = mountPage()
    await flush(w)
    await w.findAll('input')[0].setValue('33.5') // valid lat
    const t = mission.draft.target as StationaryTargetSpec
    expect(t.lat_deg).toBe(33.5)
  })

  it('treats an emptied numeric field as 0 (clamped), not NaN', async () => {
    const mission = useSimulationScenarioStore()
    mission.update({ targetType: 'stationary', target: { ...STATIONARY, lat_deg: 33 } })
    const w = mountPage()
    await flush(w)
    await w.findAll('input')[0].setValue('') // empty → 0
    const t = mission.draft.target as StationaryTargetSpec
    expect(t.lat_deg).toBe(0)
  })
})
