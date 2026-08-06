// SPDX-License-Identifier: Apache-2.0
//
// Static/Schedule binary gain-source parity across the Stage 3 and Stage 4
// run builders (Rules #9/#14/#31). Auto/catalog is legacy API compatibility,
// not an operator mode, so an old undefined draft must execute as Static.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

import { api } from '../../api/client'
import { useGncStore } from '../useGncStore'
import { useSimStore } from '../useSimStore'

beforeEach(() => {
  vi.restoreAllMocks()
  setActivePinia(createPinia())
  try { localStorage.clear() } catch { /* jsdom noop */ }
})

afterEach(() => vi.restoreAllMocks())

function mockRunResponse() {
  return {
    data: {
      preset: 'single_stage_tactical',
      duration: 0,
      steps: 0,
      final_time: 0,
      max_altitude: 0,
      flight_phase_final: 0,
      history: [],
    },
  }
}

function lastPostBody(spy: { mock: { calls: unknown[][] } }): Record<string, unknown> {
  const call = spy.mock.calls.at(-1) as unknown as [string, Record<string, unknown>]
  return call[1]
}

describe('gain source wire-up (Control card → Stage 4 /api/runs)', () => {
  it.each([
    ['legacy undefined', undefined, false],
    ['Static', false, false],
    ['Schedule', true, true],
  ] as const)('sends %s as an explicit boolean', async (_label, selected, expected) => {
    const spy = vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse() as never)
    useGncStore().update({
      control: {
        backend: 'pid-cascade',
        ...(selected === undefined ? {} : { gainScheduleEnabled: selected }),
      } as never,
    })

    await useSimStore().startMockRun()

    expect(lastPostBody(spy).gain_schedule_enabled).toBe(expected)
  })
})
