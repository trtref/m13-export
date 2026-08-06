// SPDX-License-Identifier: Apache-2.0
//
// Rule #31 + Rule #16 F12 closure — Vitest regression guard for the
// wizard-authored rocket-level mass wire-up (Page 1.6 →
// useSimStore → /api/runs POST body, single-stage path).
//
// Pre-J-R7.34.MASS no store-layer test verified that
// `draft.massProperties` survived intact through `startMockRun()` into
// the `mass_override` field of the POST body. The Python wire-level
// test (`test_run_endpoint_mass_override.py`) started from a hand-built
// JSON dict, skipping the TS store entirely — so a rename or null
// fall-through in `useSimStore` would slip through silently.
//
// This spec fills the gap by:
//
//   1. Setting `vehicle.draft.massProperties` (same shape Page 1.6 writes).
//   2. Calling `sim.startMockRun()` (spied via `api.post`).
//   3. Inspecting the POST body's `mass_override` field-by-field to
//      confirm the snake_case wire contract (Rule #14 schema parity).
//
// Locks five contracts:
//
//   a. Single-stage + massProperties present ⇒ mass_override is a
//      two-anchor object with the exact Python-side field names.
//   b. Inertia tuples round-trip in [Ixx, Iyy, Izz] order (the spec
//      contract used by the C++ StagePropertiesConfig).
//   c. Multi-stage (stages.length >= 2) ⇒ mass_override is null
//      (the multi-stage path uses stages_override[].mass_properties
//      instead — useSimStore.ts:968-982 gate).
//   d. massProperties absent ⇒ mass_override is null (bit-exact legacy).
//   e. obsolete payload_mass_kg metadata never enters the run wire
//      independently of mass_override (Rule #16 Page 1.3 wire).
//
// @req SR-DSN-MASS-WIRE-001 SR-DSN-PAYLOAD-WIRE-001
//       Rule #16 + Rule #14 Page 1.6 closure
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

import { api } from '../../api/client'
import { useVehicleStore } from '../useVehicleStore'
import { useSimStore } from '../useSimStore'
import { makeFreshStage } from '../../types/vehicle'
import type { MassPropertiesSpec } from '../../types/vehicle'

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

function nonDegenerateMass(wet: number, dry: number): MassPropertiesSpec {
  return {
    wet: { mass_kg: wet, cg_x_m: 0.55, inertia_kgm2: [0.05, 1.4, 1.4] },
    dry: { mass_kg: dry, cg_x_m: 0.50, inertia_kgm2: [0.04, 1.1, 1.1] },
  }
}

describe('useSimStore.startMockRun — mass_override (Rule #16 Page 1.6 wire, single-stage)', () => {
  it('forwards rocket-level massProperties with correct Python field names (Rule #14)', async () => {
    const vehicle = useVehicleStore()
    vehicle.update({ massProperties: nonDegenerateMass(20.0, 12.0) })

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockEmptyRunResponse() as never)
    await sim.startMockRun()

    expect(post).toHaveBeenCalledTimes(1)
    const body = post.mock.calls[0][1] as Record<string, unknown>
    const mass = body.mass_override as Record<string, Record<string, unknown>>

    expect(mass).not.toBeNull()
    expect(mass.wet).toBeDefined()
    expect(mass.dry).toBeDefined()
    expect(mass.wet.mass_kg).toBe(20.0)
    expect(mass.wet.cg_x_m).toBe(0.55)
    expect(mass.wet.inertia_kgm2).toEqual([0.05, 1.4, 1.4])
    expect(mass.dry.mass_kg).toBe(12.0)
    expect(mass.dry.cg_x_m).toBe(0.50)
    expect(mass.dry.inertia_kgm2).toEqual([0.04, 1.1, 1.1])
  })

  it('inertia tuples preserve [Ixx, Iyy, Izz] order through the wire', async () => {
    const vehicle = useVehicleStore()
    vehicle.update({
      massProperties: {
        wet: { mass_kg: 50.0, cg_x_m: 0.6, inertia_kgm2: [0.10, 2.0, 2.5] },
        dry: { mass_kg: 30.0, cg_x_m: 0.55, inertia_kgm2: [0.07, 1.5, 1.9] },
      },
    })

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockEmptyRunResponse() as never)
    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    const mass = body.mass_override as Record<string, Record<string, number[]>>
    expect(mass.wet.inertia_kgm2[0]).toBe(0.10)
    expect(mass.wet.inertia_kgm2[1]).toBe(2.0)
    expect(mass.wet.inertia_kgm2[2]).toBe(2.5)
    expect(mass.dry.inertia_kgm2[0]).toBe(0.07)
    expect(mass.dry.inertia_kgm2[1]).toBe(1.5)
    expect(mass.dry.inertia_kgm2[2]).toBe(1.9)
  })

  it('sends mass_override = null on multi-stage drafts (stages_override[].mass_properties path)', async () => {
    const vehicle = useVehicleStore()
    const stages = [makeFreshStage(1), makeFreshStage(2)]
    stages[0].massProperties = nonDegenerateMass(40, 25)
    stages[1].massProperties = nonDegenerateMass(15, 10)
    // Rocket-level mass is also set (mirrors Page 1.6's booster sync)
    // but useSimStore must suppress mass_override on multi-stage runs.
    vehicle.update({
      stages,
      massProperties: nonDegenerateMass(40, 25),
    })

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockEmptyRunResponse() as never)
    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    expect(body.mass_override).toBeNull()
    // Per-stage path: stages_override[].mass_properties carries the per-stage
    // authoring (Phase E closure). The contract for that field lives in
    // `geometry_override_wireup.spec.ts` siblings; here we just verify the
    // single-stage gate is honoured.
  })

  it('sends mass_override = null when massProperties is absent (bit-exact legacy)', async () => {
    const vehicle = useVehicleStore()
    vehicle.update({ massProperties: null })
    expect(vehicle.draft.massProperties).toBeNull()

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockEmptyRunResponse() as never)
    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    expect(body.mass_override).toBeNull()
  })

  it('never emits legacy payload_mass_kg; dry mass is the single authority', async () => {
    const vehicle = useVehicleStore()
    vehicle.update({
      massProperties: nonDegenerateMass(15.0, 10.0),
      payloadMassKg: 2.5,
    })

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockEmptyRunResponse() as never)
    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    expect('payload_mass_kg' in body).toBe(false)
    const mass = body.mass_override as Record<string, Record<string, unknown>>
    expect(mass.wet.mass_kg).toBe(15.0)
    expect(mass.dry.mass_kg).toBe(10.0)
  })

  it('omitted payloadMassKg also leaves payload_mass_kg absent', async () => {
    const vehicle = useVehicleStore()
    // freshVehicleDraft() initialises payloadMassKg to null (matching the
    // Python schema's compatibility-only `Optional[float] = None`).
    expect(vehicle.draft.payloadMassKg).toBeNull()

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockEmptyRunResponse() as never)
    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    expect('payload_mass_kg' in body).toBe(false)
  })
})
