// SPDX-License-Identifier: Apache-2.0
//
// J-R3.7.4 — Vitest regression guard for the propulsion override wire-up.
//
// Locks four contracts:
//
//   1. The Page 1.3 composer choice stored in
//      `useVehicleStore.draft.stages[0].propulsion` flows through
//      `useSimStore.startMockRun` → `runSim` → `/api/runs` as the
//      wire-shape `propulsion_override` discriminated union.
//
//   2. When the first stage is `solid` (or `propulsion` is null), the
//      wire payload's `propulsion_override` is `null` — i.e. the
//      server takes the legacy bit-exact solid CSV path. A regression
//      here would silently change every legacy run's trajectory.
//
//   3. `RunResponse.propulsion` (populated server-side only when the
//      override was consumed) round-trips into
//      `useSimStore.draft.verdict.propulsion` so Page 4.5 can render
//      the audit panel.
//
//   4. Legacy runs leave `verdict.propulsion` null so the panel hides
//      itself (no spurious "null engine" render).
//
// @req SR-PROP-WIRE-001 SR-PROP-WIRE-002 SR-PROP-WIRE-003
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

import { api } from '../../api/client'
import {
  HYBRID_DEFAULTS,
  LIQUID_DEFAULTS,
  SOLID_DEFAULTS,
  type StagePreviewInput,
} from '@/api/propulsionPreview'
import type { PropulsionOverrideRequest, PropulsionReport } from '@/api/sim'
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

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------
function solidInput(name = 'Booster'): StagePreviewInput {
  return {
    name,
    kind: 'solid',
    dry_mass_kg: 50,
    propellant_mass_kg: 200,
    solid: { ...SOLID_DEFAULTS },
  }
}

function liquidInput(name = 'Sustainer'): StagePreviewInput {
  return {
    name,
    kind: 'liquid',
    dry_mass_kg: 30,
    propellant_mass_kg: 80,
    liquid: { ...LIQUID_DEFAULTS },
  }
}

function hybridInput(name = 'Kick'): StagePreviewInput {
  return {
    name,
    kind: 'hybrid',
    dry_mass_kg: 20,
    propellant_mass_kg: 60,
    hybrid: { ...HYBRID_DEFAULTS },
  }
}

function mockRunResponse(propulsion: PropulsionReport | null = null) {
  return {
    data: {
      preset: 'single_stage_tactical',
      duration: 0,
      steps: 0,
      final_time: 0,
      max_altitude: 0,
      flight_phase_final: 0,
      history: [],
      propulsion,
    },
  }
}

function sampleLiquidReport(): PropulsionReport {
  return {
    kind: 'liquid',
    burn_time_s: 12.5,
    total_impulse_Ns: 625_000,
    avg_thrust_sl_N: 50_000,
    avg_isp_s: 290.0,
    nozzle_exit_area_m2: 0.03,
    propellant_consumed_kg: 80.0,
    propellant_initial_kg: 80.0,
    reached_steady_state: true,
    burned_to_grain_outer: false,
  }
}

function attachStage(vehicle: ReturnType<typeof useVehicleStore>, p: StagePreviewInput) {
  // The vehicle store seeds `stages` as an empty list on first load,
  // so we patch in a single booster with the composer choice attached.
  vehicle.update({
    stages: [
      {
        index: 1,
        name: p.name,
        finConfig: 'X',
        finCount: 4,
        finLocation: 'tail',
        propulsion: { ...p },
      },
    ],
  })
}

// ---------------------------------------------------------------------------
// 1. Legacy solid path
// ---------------------------------------------------------------------------
describe('useSimStore.startMockRun — legacy solid path', () => {
  it('sends propulsion_override = null when vehicle.stages is empty', async () => {
    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse() as never)

    await sim.startMockRun()

    expect(post).toHaveBeenCalledTimes(1)
    const body = post.mock.calls[0][1] as Record<string, unknown>
    expect(body.propulsion_override).toBeNull()
  })

  it('sends propulsion_override = null when the booster is solid', async () => {
    const vehicle = useVehicleStore()
    attachStage(vehicle, solidInput())

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse() as never)

    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    expect(body.propulsion_override).toBeNull()
  })

  it('leaves verdict.propulsion null after a legacy solid run', async () => {
    const sim = useSimStore()
    vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse(null) as never)

    await sim.startMockRun()

    expect(sim.draft.verdict).not.toBeNull()
    expect(sim.draft.verdict?.propulsion).toBeNull()
  })
})

// ---------------------------------------------------------------------------
// 2. Liquid override
// ---------------------------------------------------------------------------
describe('useSimStore.startMockRun — liquid override wire-up', () => {
  it('emits a wire-shape liquid override on /api/runs', async () => {
    const vehicle = useVehicleStore()
    attachStage(vehicle, liquidInput())

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(
      mockRunResponse(sampleLiquidReport()) as never,
    )

    await sim.startMockRun()

    expect(post).toHaveBeenCalledTimes(1)
    const body = post.mock.calls[0][1] as Record<string, unknown>
    const override = body.propulsion_override as PropulsionOverrideRequest
    expect(override).not.toBeNull()
    expect(override.kind).toBe('liquid')
    expect(override.propellant_mass_kg).toBe(80)
    expect(override.liquid).toBeDefined()
    expect(override.liquid?.name).toBe('Sustainer')
    // Field-by-field check: any drift between composer inputs and
    // wire shape is caught here (server-side 422 would fire otherwise).
    expect(override.liquid?.nominal_thrust_vac_N).toBe(LIQUID_DEFAULTS.nominal_thrust_vac_N)
    expect(override.liquid?.isp_vac_s).toBe(LIQUID_DEFAULTS.isp_vac_s)
    expect(override.liquid?.isp_sl_s).toBe(LIQUID_DEFAULTS.isp_sl_s)
    expect(override.liquid?.mixture_ratio).toBe(LIQUID_DEFAULTS.mixture_ratio)
    expect(override.liquid?.throttle_command).toBe(LIQUID_DEFAULTS.throttle)
    // SL thrust must never exceed vac (else 422).
    expect(override.liquid?.nominal_thrust_sl_N).toBeLessThanOrEqual(
      override.liquid?.nominal_thrust_vac_N ?? 0,
    )
  })

  it('round-trips RunResponse.propulsion into verdict.propulsion', async () => {
    const vehicle = useVehicleStore()
    attachStage(vehicle, liquidInput())

    const sim = useSimStore()
    const report = sampleLiquidReport()
    vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse(report) as never)

    await sim.startMockRun()

    expect(sim.draft.verdict?.propulsion).toEqual(report)
  })
})

// ---------------------------------------------------------------------------
// 3. Hybrid override
// ---------------------------------------------------------------------------
describe('useSimStore.startMockRun — hybrid override wire-up', () => {
  it('emits a wire-shape hybrid override with the composer + synthesised anchors', async () => {
    const vehicle = useVehicleStore()
    attachStage(vehicle, hybridInput())

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(
      mockRunResponse({
        kind: 'hybrid',
        burn_time_s: 30,
        total_impulse_Ns: 200_000,
        avg_thrust_sl_N: 6_500,
        avg_isp_s: 260,
        nozzle_exit_area_m2: 0.012,
        propellant_consumed_kg: 55,
        propellant_initial_kg: 60,
        reached_steady_state: true,
        burned_to_grain_outer: false,
      }) as never,
    )

    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    const override = body.propulsion_override as PropulsionOverrideRequest
    expect(override.kind).toBe('hybrid')
    expect(override.propellant_mass_kg).toBe(60)
    expect(override.hybrid).toBeDefined()
    // Operator-facing fields round-trip untouched.
    expect(override.hybrid?.grain_outer_radius_m).toBe(
      HYBRID_DEFAULTS.grain_outer_radius_m,
    )
    expect(override.hybrid?.of_design).toBe(HYBRID_DEFAULTS.of_design)
    expect(override.hybrid?.max_ox_flow_kg_s).toBe(HYBRID_DEFAULTS.max_ox_flow_kg_s)
    // Synthesised anchors are present + monotonic around design.
    expect(override.hybrid?.of_lean).toBeLessThan(HYBRID_DEFAULTS.of_design)
    expect(override.hybrid?.of_rich).toBeGreaterThan(HYBRID_DEFAULTS.of_design)
  })
})
