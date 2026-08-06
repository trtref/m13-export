// SPDX-License-Identifier: Apache-2.0
//
// J-ACT-MODEL — Vitest cross-store guard for the simulation fin-servo
// model wire-up (Rule #9 + Rule #16).
//
// Locks the GNC store (Stage 3.5 Allocation) → sim store → /api/runs edge:
//
//   1. When `gnc.draft.actuators` is null (Stage 3.5 never visited),
//      `actuator_override` ships as null — the simulator uses its generic
//      default actuator dynamics (bit-exact legacy).
//   2. When `actuators.finServoModel` is set, `useSimStore.startMockRun`
//      forwards it as `actuator_override` with the camelCase UI fields
//      converted to the snake_case wire shape (Rule #14 parity).
//   3. A null `finServoModel` inside a non-null `actuators` also ships
//      null (no override) — bit-exact.
//   4. The generic default round-trips verbatim (still bit-exact, since
//      presets.py builds the same numbers).
//
// This is DISTINCT from the Stage 6.0 Components hardware servo pick: the
// model is the plant the autopilot is designed against (sim-time), the
// hardware is procurement (post-sim).
//
// @req SR-DSN-ACTUATOR-MODEL-WIRE-001 Rule #9 Rule #16 Rule #14
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

import { api } from '../../api/client'
import { useSimStore } from '../useSimStore'
import { useGncStore } from '../useGncStore'
import {
  freshFinServoModel,
  type ActuatorSubsystems,
  type FinServoModelSpec,
} from '@/types/gnc'

beforeEach(() => {
  vi.restoreAllMocks()
  setActivePinia(createPinia())
  try { localStorage.clear() } catch { /* jsdom noop */ }
})

afterEach(() => {
  vi.restoreAllMocks()
})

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

function setFinServo(
  model: FinServoModelSpec | null,
  opts: Partial<ActuatorSubsystems> = {},
) {
  const gnc = useGncStore()
  gnc.update({
    actuators: {
      hasTVC: false,
      hasRCS: false,
      rcsConfig: null,
      finServoModel: model,
      ...opts,
    } satisfies ActuatorSubsystems,
  })
}

// Real measured XQ-BLS8145C — non-default fixture distinct from the
// generic (0.025 / ±15 / 300).
const _XQ: FinServoModelSpec = {
  tauServoS: 0.0314,
  deltaMaxDeg: 20.0,
  deltaMinDeg: -20.0,
  rateMaxDps: 492.0,
}

describe('useSimStore.startMockRun — actuator_override legacy path', () => {
  it('sends actuator_override = null when gnc.actuators is null', async () => {
    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse() as never)

    await sim.startMockRun()

    expect(post).toHaveBeenCalledTimes(1)
    const body = post.mock.calls[0][1] as Record<string, unknown>
    expect(body.actuator_override).toBeNull()
  })

  it('sends actuator_override = null when finServoModel is null', async () => {
    setFinServo(null)
    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse() as never)

    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    expect(body.actuator_override).toBeNull()
  })
})

describe('useSimStore.startMockRun — actuator_override wire-up', () => {
  it('forwards a snake_case actuator_override (camelCase UI → wire)', async () => {
    setFinServo({ ..._XQ })
    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse() as never)

    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    const ov = body.actuator_override as Record<string, unknown>
    expect(ov).not.toBeNull()
    expect(ov.kind).toBe('first_order')
    expect(ov.tau_servo_s).toBe(0.0314)
    expect(ov.delta_max_deg).toBe(20.0)
    expect(ov.delta_min_deg).toBe(-20.0)
    expect(ov.rate_max_dps).toBe(492.0)
    // No stray camelCase keys leaked onto the wire (Rule #14).
    expect(ov.tauServoS).toBeUndefined()
    expect(ov.deltaMaxDeg).toBeUndefined()
  })

  it('honours operator edits to a single field', async () => {
    setFinServo({ ..._XQ, rateMaxDps: 120.0 })
    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse() as never)

    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    const ov = body.actuator_override as Record<string, unknown>
    expect(ov.rate_max_dps).toBe(120.0)
  })

  it('forwards Ideal as an explicit execution mode without fabricating values', async () => {
    setFinServo({ ..._XQ, source: 'ideal' })
    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse() as never)

    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    const ov = body.actuator_override as Record<string, unknown>
    expect(ov.kind).toBe('ideal')
    expect(ov.tau_servo_s).toBe(0.0314)
    expect(ov.rate_max_dps).toBe(492.0)
  })

  it('forwards the generic default verbatim (bit-exact with presets.py)', async () => {
    setFinServo(freshFinServoModel())
    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse() as never)

    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    const ov = body.actuator_override as Record<string, unknown>
    expect(ov.tau_servo_s).toBe(0.025)
    expect(ov.delta_max_deg).toBe(15.0)
    expect(ov.delta_min_deg).toBe(-15.0)
    expect(ov.rate_max_dps).toBe(300.0)
  })
})

describe('freshFinServoModel defaults', () => {
  it('matches the presets.py generic hard-coded fallback', () => {
    // Bit-exact contract: an untouched draft reproduces every
    // pre-J-ACT-MODEL trajectory. These four numbers MUST equal the
    // defaults in `presets.build_simulator_with_aero_report`.
    const m = freshFinServoModel()
    expect(m.tauServoS).toBe(0.025)
    expect(m.deltaMaxDeg).toBe(15.0)
    expect(m.deltaMinDeg).toBe(-15.0)
    expect(m.rateMaxDps).toBe(300.0)
    expect(m.source).toBe('custom')
    expect(m.catalogRef).toBeNull()
  })
})
