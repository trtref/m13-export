// SPDX-License-Identifier: Apache-2.0
//
// Rule #31 Gap #3 closure — Vitest regression guard for the wizard-authored
// frame geometry wire-up (Page 1.2 → useSimStore → /api/runs POST body).
//
// Pre-fix, no test verified that the store-layer rename
// `draft.frame.wallThicknessMm` → `geometry_override.wall_thickness_mm`
// survived intact. The API-layer test (`sim.spec.ts`) only checked
// `geometry_override === null` on the default path, and the Python
// wire-level test (`test_run_endpoint_geometry_override.py`) started
// from a hand-built JSON dict, skipping the TS store entirely.
//
// This spec fills the gap by:
//
//   1. Setting `vehicle.draft.frame` (same shape Page 1.2 writes).
//   2. Calling `sim.startMockRun()` (spied via `api.post`).
//   3. Inspecting the POST body's `geometry_override` object field-by-field
//      to confirm the TS → Python field rename is correct.
//
// Locks four contracts:
//
//   a. Frame present → geometry_override is a 3-field object with the
//      exact Python-side field names (Rule #14 schema parity).
//   b. wallThicknessMm → wall_thickness_mm rename is preserved.
//   c. Frame absent → geometry_override is null (bit-exact legacy).
//   d. Non-default wall thickness survives the round-trip (Gap #1 closure
//      regression guard — a 3 mm wall must not snap to 2 mm).
//
// @req SR-DSN-GEOMETRY-WIRE-001 Rule #16 + Rule #14 Page 1.2 closure
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

import { api } from '../../api/client'
import { useVehicleStore } from '../useVehicleStore'
import { useSimStore } from '../useSimStore'

beforeEach(() => {
  vi.restoreAllMocks()
  setActivePinia(createPinia())
  try { localStorage.clear() } catch { /* jsdom noop */ }
})

afterEach(() => {
  vi.restoreAllMocks()
})

function mockEmptyRunResponse() {
  return {
    data: {
      preset: 'single_stage_tactical',
      duration: 0,
      steps: 0,
      final_time: 0,
      max_altitude: 0,
      flight_phase_final: 0,
      history: [],
      propulsion: null,
    },
  }
}

describe('useSimStore.startMockRun — geometry_override (Rule #16 Page 1.2 wire)', () => {
  it('forwards frame dimensions with correct Python field names (Rule #14)', async () => {
    const vehicle = useVehicleStore()
    vehicle.update({
      frame: {
        length_m: 1.5,
        diameter_m: 0.2,
        finenessRatio: 1.5 / 0.2,
        wallThicknessMm: 3.0,
      },
    })

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockEmptyRunResponse() as never)
    await sim.startMockRun()

    expect(post).toHaveBeenCalledTimes(1)
    const body = post.mock.calls[0][1] as Record<string, unknown>
    const geo = body.geometry_override as Record<string, number>

    expect(geo).not.toBeNull()
    expect(geo.length_m).toBe(1.5)
    expect(geo.diameter_m).toBe(0.2)
    expect(geo.wall_thickness_mm).toBe(3.0)
  })

  it('wallThicknessMm → wall_thickness_mm rename is exact (Rule #14 schema parity)', async () => {
    const vehicle = useVehicleStore()
    vehicle.update({
      frame: {
        length_m: 1.0,
        diameter_m: 0.13,
        finenessRatio: 1.0 / 0.13,
        wallThicknessMm: 4.5,
      },
    })

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockEmptyRunResponse() as never)
    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    const geo = body.geometry_override as Record<string, number>

    expect(geo.wall_thickness_mm).toBe(4.5)
    expect(geo).not.toHaveProperty('wallThicknessMm')
    expect(geo).not.toHaveProperty('wallThickness_mm')
    expect(geo).not.toHaveProperty('wall_thickness_m')
  })

  it('sends geometry_override = null when frame is absent (bit-exact legacy)', async () => {
    const vehicle = useVehicleStore()
    expect(vehicle.draft.frame).toBeNull()

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockEmptyRunResponse() as never)
    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    expect(body.geometry_override).toBeNull()
  })

  it('non-default wall thickness (3 mm) survives the store round-trip (Gap #1 regression)', async () => {
    const vehicle = useVehicleStore()
    vehicle.update({
      frame: {
        length_m: 2.0,
        diameter_m: 0.3,
        finenessRatio: 2.0 / 0.3,
        wallThicknessMm: 5.0,
      },
    })

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockEmptyRunResponse() as never)
    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    const geo = body.geometry_override as Record<string, number>

    expect(geo.wall_thickness_mm).toBe(5.0)
    expect(geo.length_m).toBe(2.0)
    expect(geo.diameter_m).toBe(0.3)
  })
})
