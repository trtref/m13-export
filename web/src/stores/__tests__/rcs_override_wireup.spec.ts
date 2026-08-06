// SPDX-License-Identifier: Apache-2.0
//
// J-R3.6.7 — Vitest regression guard for the cold-gas RCS wire-up.
//
// Locks four contracts:
//
//   1. When `gnc.draft.actuators.hasRCS === true` AND
//      `rcsConfig` is non-null, `useSimStore.startMockRun` forwards
//      the config to `/api/runs` as `rcs_override` with the right
//      shape (thrusters array + config + initial_propellant_mass_kg).
//
//   2. When the official GNC toggle is false (even if `rcsConfig` is
//      populated), the wire payload keeps `rcs_override` as `null` —
//      legacy bit-exact path. This lets the operator toggle RCS off
//      without losing their thruster geometry edits.
//
//   3. When the official toggle is true but `rcsConfig === null`, the wire
//      payload still keeps `rcs_override` as `null` (the wizard
//      seeds `rcsConfig` on the toggle event; this branch guards
//      against malformed drafts loaded from old localStorage).
//
//   4. Historical `vehicle.draft.components` RCS values are ignored.
//
//   5. `RunResponse.rcs` round-trips into
//      `useSimStore.draft.verdict.rcs` so Page 4.5 can render the
//      `RcsReportPanel`.
//
// @req SR-RCS-WIRE-001 SR-RCS-WIRE-002 SR-RCS-WIRE-003
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

import * as simApi from '@/api/sim'
import type { RcsReport } from '@/api/sim'
import {
  freshComponentsConfig,
  freshRcsConfig,
  type RcsConfigUi,
} from '@/types/components'
import type { ActuatorSubsystems } from '@/types/gnc'
import { useSimStore } from '../useSimStore'
import { useVehicleStore } from '../useVehicleStore'
import { useGncStore } from '../useGncStore'

beforeEach(() => {
  vi.restoreAllMocks()
  setActivePinia(createPinia())
  try {
    localStorage.clear()
  } catch {
    /* jsdom noop */
  }
})

afterEach(() => {
  vi.restoreAllMocks()
})

function mockRunResponse(rcs: RcsReport | null = null) {
  return {
    preset: 'single_stage_tactical',
    duration: 0,
    steps: 0,
    final_time: 0,
    max_altitude: 0,
    flight_phase_final: 0,
    history: [],
    rcs,
  }
}

function sampleRcsReport(): RcsReport {
  return {
    n_thrusters: 4,
    firing_counts: [120, 80, 100, 60],
    total_firings: 360,
    initial_propellant_kg: 0.5,
    final_propellant_kg: 0.42,
    propellant_consumed_kg: 0.08,
    propellant_fraction_remaining: 0.84,
    final_tank_pressure_Pa: 1.95e6,
    initial_tank_pressure_Pa: 2.0e6,
    tank_pressure_ratio: 0.975,
    cumulative_impulse_Ns: 72.0,
    verdict: 'Nominal',
    most_active_thruster: 0,
    thruster_utilization: [1.0, 0.667, 0.833, 0.5],
    final_force_magnitude_N: 9.5,
    final_moment_magnitude_Nm: 4.7,
  }
}

function attachGncActuators(
  overrides: Partial<{
    hasRCS: boolean
    rcsConfig: RcsConfigUi | null
  }>,
) {
  useGncStore().update({
    actuators: {
      hasTVC: false,
      hasRCS: false,
      rcsConfig: null,
      finServoModel: null,
      ...overrides,
    } satisfies ActuatorSubsystems,
  })
}

function attachHistoricalComponents(
  overrides: Partial<{
    hasRCS: boolean
    rcsConfig: RcsConfigUi | null
  }>,
) {
  const components = {
    ...freshComponentsConfig(),
    ...overrides,
  }
  useVehicleStore().update({
    components: components as unknown as Record<string, unknown>,
  })
}

// ---------------------------------------------------------------------------
// 1. Legacy path — no RCS, rcs_override = null
// ---------------------------------------------------------------------------
describe('useSimStore.startMockRun — official GNC RCS authority', () => {
  it('sends rcs_override = null when GNC actuators are unset', async () => {
    const sim = useSimStore()
    const post = vi
      .spyOn(simApi, 'runSim')
      .mockResolvedValue(mockRunResponse() as never)

    await sim.startMockRun()

    expect(sim.draft.verdict?.error).toBeNull()
    expect(post).toHaveBeenCalledTimes(1)
    const body = post.mock.calls[0][0] as Record<string, unknown>
    expect(body.rcs_override).toBeNull()
  })

  it('sends rcs_override = null when hasRCS is false', async () => {
    attachGncActuators({
      hasRCS: false,
      rcsConfig: freshRcsConfig(), // populated but disabled
    })

    const sim = useSimStore()
    const post = vi
      .spyOn(simApi, 'runSim')
      .mockResolvedValue(mockRunResponse() as never)

    await sim.startMockRun()

    const body = post.mock.calls[0][0] as Record<string, unknown>
    expect(body.rcs_override).toBeNull()
  })

  it('fails loud when hasRCS is true but rcsConfig is missing', async () => {
    attachGncActuators({
      hasRCS: true,
      rcsConfig: null, // malformed draft
    })

    const sim = useSimStore()
    const post = vi
      .spyOn(simApi, 'runSim')
      .mockResolvedValue(mockRunResponse() as never)

    await sim.startMockRun()

    expect(post).not.toHaveBeenCalled()
    expect(sim.draft.verdict?.error).toContain('RCS is enabled')
  })

  it('leaves verdict.rcs null after a legacy run', async () => {
    const sim = useSimStore()
    vi.spyOn(simApi, 'runSim').mockResolvedValue(mockRunResponse(null) as never)

    await sim.startMockRun()

    expect(sim.draft.verdict?.rcs).toBeNull()
  })

  it('ignores populated RCS values in historical vehicle.components', async () => {
    attachHistoricalComponents({
      hasRCS: true,
      rcsConfig: freshRcsConfig(),
    })

    const sim = useSimStore()
    const post = vi
      .spyOn(simApi, 'runSim')
      .mockResolvedValue(mockRunResponse() as never)

    await sim.startMockRun()

    const body = post.mock.calls[0][0] as Record<string, unknown>
    expect(body.rcs_override).toBeNull()
  })
})

// ---------------------------------------------------------------------------
// 2. RCS override — happy path
// ---------------------------------------------------------------------------
describe('useSimStore.startMockRun — RCS override wire-up', () => {
  it('forwards a wire-shape rcs_override on /api/runs', async () => {
    attachGncActuators({
      hasRCS: true,
      rcsConfig: freshRcsConfig(),
    })

    const sim = useSimStore()
    const post = vi
      .spyOn(simApi, 'runSim')
      .mockResolvedValue(mockRunResponse(sampleRcsReport()) as never)

    await sim.startMockRun()

    const body = post.mock.calls[0][0] as Record<string, unknown>
    const override = body.rcs_override as Record<string, unknown>
    expect(override).not.toBeNull()
    // Native allocator vector has one ± pair per body axis.
    const thrusters = override.thrusters as unknown[]
    expect(thrusters).toHaveLength(6)
    // Each thruster has the wire fields.
    const t0 = thrusters[0] as Record<string, unknown>
    expect(t0.name).toBe('roll-positive')
    expect(t0.direction_body).toEqual([0, 0, +1])
    expect(t0.position_body).toEqual([0, 0.5, 0])
    expect(t0.nominal_thrust_N).toBe(10)
    expect(t0.specific_impulse_s).toBe(70)
    expect(t0.min_pulse_width_s).toBe(0.005)
    // Config block round-trips.
    const config = override.config as Record<string, unknown>
    expect(config.regulator_pressure_Pa).toBe(2.0e6)
    expect(config.shutoff_pressure_Pa).toBe(0.5e6)
    expect(config.gamma_adiabatic).toBe(1.0)
    expect(override.initial_propellant_mass_kg).toBe(0.5)
  })

  it('round-trips RunResponse.rcs into verdict.rcs', async () => {
    attachGncActuators({
      hasRCS: true,
      rcsConfig: freshRcsConfig(),
    })

    const sim = useSimStore()
    const report = sampleRcsReport()
    vi.spyOn(simApi, 'runSim').mockResolvedValue(
      mockRunResponse(report) as never,
    )

    await sim.startMockRun()

    expect(sim.draft.verdict?.rcs).toEqual(report)
  })

  it('honours operator edits to thruster geometry', async () => {
    const customConfig = freshRcsConfig()
    customConfig.thrusters[0].nominal_thrust_N = 25.0
    customConfig.thrusters[0].direction_body = [0, 0, +1]
    customConfig.initial_propellant_mass_kg = 1.5
    attachGncActuators({
      hasRCS: true,
      rcsConfig: customConfig,
    })

    const sim = useSimStore()
    const post = vi
      .spyOn(simApi, 'runSim')
      .mockResolvedValue(mockRunResponse() as never)

    await sim.startMockRun()

    const body = post.mock.calls[0][0] as Record<string, unknown>
    const override = body.rcs_override as Record<string, unknown>
    const t0 = (override.thrusters as unknown[])[0] as Record<string, unknown>
    expect(t0.nominal_thrust_N).toBe(25.0)
    expect(override.initial_propellant_mass_kg).toBe(1.5)
  })
})

// ---------------------------------------------------------------------------
// 3. freshRcsConfig — default array sanity
// ---------------------------------------------------------------------------
describe('freshRcsConfig defaults', () => {
  it('produces a six-thruster ±roll + ±pitch + ±yaw array', () => {
    const cfg = freshRcsConfig()
    expect(cfg.thrusters).toHaveLength(6)
    const names = cfg.thrusters.map((t) => t.name)
    expect(names).toEqual([
      'roll-positive',
      'roll-negative',
      'pitch-positive',
      'pitch-negative',
      'yaw-positive',
      'yaw-negative',
    ])
  })

  it('physically realizes the native ±axis pulse order at 5 N·m', () => {
    const moments = freshRcsConfig().thrusters.map((thruster) => {
      const [rx, ry, rz] = thruster.position_body
      const force = thruster.direction_body.map(
        (component) => component * thruster.nominal_thrust_N,
      ) as [number, number, number]
      const [fx, fy, fz] = force
      return [
        ry * fz - rz * fy,
        rz * fx - rx * fz,
        rx * fy - ry * fx,
      ].map((value) => (value === 0 ? 0 : value))
    })
    expect(moments).toEqual([
      [5, 0, 0],
      [-5, 0, 0],
      [0, 5, 0],
      [0, -5, 0],
      [0, 0, 5],
      [0, 0, -5],
    ])
  })

  it('every thruster has min_pulse_width_s < simulator dt', () => {
    // Simulator dt = 0.01s; below 0.020 (the cold-gas default) the
    // model suppresses pulses entirely. The wizard's freshRcsConfig
    // MUST honour a value below dt so the default array can actually
    // fire when the operator runs the sim.
    const cfg = freshRcsConfig()
    for (const t of cfg.thrusters) {
      expect(t.min_pulse_width_s).toBeLessThan(0.01)
    }
  })

  it('regulator_pressure_Pa > shutoff_pressure_Pa', () => {
    const cfg = freshRcsConfig()
    expect(cfg.regulator_pressure_Pa).toBeGreaterThan(cfg.shutoff_pressure_Pa)
  })

  it('initial_propellant_mass_kg > 0', () => {
    expect(freshRcsConfig().initial_propellant_mass_kg).toBeGreaterThan(0)
  })
})
