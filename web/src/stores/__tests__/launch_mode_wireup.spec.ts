// SPDX-License-Identifier: Apache-2.0
//
// R3.8.4 + R3.8.5 — Vitest regression guard for the launch-mode wire-up.
//
// Locks four contracts:
//
//   1. ``freshSimulationScenarioDraft()`` returns a draft whose `launchMode` is
//      a default-seeded `freshLaunchModeSpec()` (mode='ground') — NOT
//      `null` (J-MIS-LAUNCHMODE-DIFF-SYMMETRY, 2026-06-05). The pre-fix
//      `null` was the "legacy ground sentinel" but it broke the per-page
//      diff panel: Page 2.2's `selectMode` always materialised the full
//      spec on click (via `patchLaunchMode` spreading
//      `launchMode.value ?? freshLaunchModeSpec()`), so `null vs
//      {17-field object}` made the diff engine emit ONE path
//      (`launchMode`) carrying the WHOLE object as JSON. Symmetrising
//      the seed makes baseline + live draft shape-equal; the diff engine
//      decomposes per-field and only edited fields surface. Wire-safe:
//      see the dispatcher tests below — the TS layer still collapses
//      `{ mode: 'ground', ...defaults, launcher_type: null }` back to
//      `null` on the wire.
//
//   2. ``freshLaunchModeSpec()`` returns a defaults object whose fields
//      match the server's pydantic schema 1-to-1 (mode = 'ground',
//      carrier_altitude_m = 6000, deck_altitude_m = 20, etc.). A drift
//      here would silently fall back to 0 carrier altitude → "rocket
//      starts at the pad" UX bug.
//
//   3. ``useSimStore.startMockRun`` forwards the picker's choice to
//      `runSim` when `mode !== 'ground'` OR a non-free launcher archetype
//      is picked (J-R7.21.21 — Page 2.3 LauncherTypePicker reaches the
//      sim even for ground launches). A pure ground launch with no / a
//      free_body launcher hits the legacy server path bit-exactly (null
//      in the wire payload). This invariant survives the
//      `freshSimulationScenarioDraft()` change above because the `hasLauncherArchetype`
//      check (`launcher_type != null && launcher_type !== 'free_body'`)
//      is independent of `launchMode.mode`.
//
//   4. The same dispatcher leaves the wire payload null for an untouched
//      picker — either pre-J-MIS-LAUNCHMODE-DIFF-SYMMETRY
//      (`launchMode === null`) or post-fix (`launchMode === { mode:
//      'ground', ...defaults }` with no `launcher_type`).
//
// @req SR-AER-AIR-LAUNCH-001 SR-AER-SHIP-LAUNCH-001
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

import { api } from '../../api/client'
import {
  freshLaunchModeSpec,
  freshSimulationScenarioDraft,
  type LaunchModeSpec,
} from '@/types/simulationScenario'
import { useSimulationScenarioStore } from '../useSimulationScenarioStore'
import { useSimStore } from '../useSimStore'
import { switchLauncherArchetype } from '@/composers/launcherTypeTransition'

beforeEach(() => {
  vi.restoreAllMocks()
  setActivePinia(createPinia())
  // Ensure a clean localStorage so previous tests don't pollute the draft.
  try { localStorage.clear() } catch { /* ignore (jsdom may differ) */ }
})

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('freshSimulationScenarioDraft.launchMode', () => {
  it('starts as a default-seeded LaunchModeSpec (mode=ground) so baseline + draft share a shape (J-MIS-LAUNCHMODE-DIFF-SYMMETRY 2026-06-05)', () => {
    // Pre-fix this was `null`, the "legacy ground sentinel". The wizard's
    // `selectMode` always materialised a full spec on click, so the diff
    // engine saw `null vs {17 fields}` and splatted the WHOLE launchMode
    // object as one row in the per-page diff panel. Symmetric default
    // makes the diff per-field; wire layer (`startMockRun`, tested below)
    // still collapses to `null` for ground+no-launcher, so the wire stays
    // bit-exact with the legacy behaviour.
    expect(freshSimulationScenarioDraft().launchMode).toEqual(freshLaunchModeSpec())
  })

  it('repairs stale localStorage discriminator payload before the first PATCH (Rule #115)', () => {
    const storage = new Map<string, string>()
    vi.stubGlobal('localStorage', {
      getItem: (key: string) => storage.get(key) ?? null,
      setItem: (key: string, value: string) => storage.set(key, value),
      removeItem: (key: string) => storage.delete(key),
      clear: () => storage.clear(),
    })
    const stale = freshSimulationScenarioDraft()
    stale.launchMode = {
      ...freshLaunchModeSpec(),
      launcher_type: 'free_body',
      launcher_config: {
        tube_length_m: 3.3,
        tube_inner_diameter_m: 2.44,
      },
    } as unknown as LaunchModeSpec
    localStorage.setItem('jihad.simulationScenario.draft.v1', JSON.stringify(stale))

    const mission = useSimulationScenarioStore()

    expect(mission.draft.launchMode?.launcher_type).toBe('free_body')
    expect(mission.draft.launchMode).not.toHaveProperty('launcher_config')
    expect(
      JSON.parse(localStorage.getItem('jihad.simulationScenario.draft.v1') ?? '{}')
        .launchMode,
    ).not.toHaveProperty('launcher_config')
  })

  it('rejects an explicit mixed launcher pair at the store update boundary', () => {
    const mission = useSimulationScenarioStore()
    const before = mission.draft.launchMode

    mission.update({
      launchMode: {
        ...freshLaunchModeSpec(),
        launcher_type: 'free_body',
        launcher_config: {
          rail_length_m: 7,
          bore_diameter_m: 0.15,
        },
      } as unknown as LaunchModeSpec,
    })

    expect(mission.draft.launchMode).toBe(before)
    expect(mission.lastError).toContain('Launcher transition rejected')
    expect(mission.serverState).toBe('error')
  })

  it('repairs a stale localStorage target pair before the first PATCH (Rule #115)', () => {
    const storage = new Map<string, string>()
    vi.stubGlobal('localStorage', {
      getItem: (key: string) => storage.get(key) ?? null,
      setItem: (key: string, value: string) => storage.set(key, value),
      removeItem: (key: string) => storage.delete(key),
      clear: () => storage.clear(),
    })
    const stale = freshSimulationScenarioDraft()
    stale.targetType = 'moving'
    stale.target = {
      type: 'stationary', lat_deg: 33, lon_deg: 35, alt_m: 0,
      facility: 'old aim point', radius_m: 5, cep_m: 5, tot_s: null,
    } as never
    localStorage.setItem('jihad.simulationScenario.draft.v1', JSON.stringify(stale))

    const mission = useSimulationScenarioStore()

    expect(mission.draft.targetType).toBe('moving')
    expect(mission.draft.target).toBeNull()
    expect(
      JSON.parse(localStorage.getItem('jihad.simulationScenario.draft.v1') ?? '{}').target,
    ).toBeNull()
  })

  it('store boundary atomically clears target when targetType changes directly', () => {
    const mission = useSimulationScenarioStore()
    mission.update({
      targetType: 'stationary',
      target: {
        type: 'stationary', lat_deg: 33, lon_deg: 35, alt_m: 0,
        facility: 'aim point', radius_m: 5, cep_m: 5, tot_s: null,
      },
    })

    mission.update({ targetType: 'moving' })

    expect(mission.draft.targetType).toBe('moving')
    expect(mission.draft.target).toBeNull()
  })
})

describe('freshLaunchModeSpec', () => {
  it('defaults the discriminator to "ground"', () => {
    expect(freshLaunchModeSpec().mode).toBe('ground')
  })

  it('mirrors the server schema defaults for the air-launch fields', () => {
    const s = freshLaunchModeSpec()
    expect(s.carrier_altitude_m).toBe(6000)
    expect(s.carrier_speed_mps).toBe(250)
    expect(s.carrier_heading_deg).toBe(0)
    expect(s.carrier_pitch_deg).toBe(0)
  })

  it('mirrors the server schema defaults for the ship-launch fields', () => {
    const s = freshLaunchModeSpec()
    expect(s.deck_altitude_m).toBe(20)
    expect(s.canister_eject_velocity_mps).toBe(30)
    expect(s.launcher_elevation_deg).toBe(90)
    expect(s.vessel_speed_mps).toBe(0)
  })
})

describe('useSimStore.startMockRun forwards launch_mode', () => {
  it('passes launch_mode = null when the wizard has not touched the picker', async () => {
    // Pre-J-MIS-LAUNCHMODE-DIFF-SYMMETRY this guarded `launchMode === null`;
    // post-fix the draft starts as `freshLaunchModeSpec()` (mode='ground', no
    // `launcher_type`), but the dispatcher still collapses to `null` on the
    // wire because `hasLauncherArchetype === false`. Same bit-exact wire
    // payload, looser local-shape invariant.
    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        preset: 'single_stage_tactical',
        duration: 0,
        steps: 0,
        final_time: 0,
        max_altitude: 0,
        flight_phase_final: 0,
        history: [],
      },
    } as never)

    await sim.startMockRun()

    expect(post).toHaveBeenCalledTimes(1)
    const body = post.mock.calls[0][1] as Record<string, unknown>
    expect(body.launch_mode).toBeNull()
  })

  it('passes launch_mode = null when the user explicitly selected "ground"', async () => {
    const mission = useSimulationScenarioStore()
    mission.update({
      launchMode: { ...freshLaunchModeSpec(), mode: 'ground' },
    })

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        preset: 'single_stage_tactical',
        duration: 0,
        steps: 0,
        final_time: 0,
        max_altitude: 0,
        flight_phase_final: 0,
        history: [],
      },
    } as never)

    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    // Explicit ground = legacy bit-exact path. We send null so the server
    // does not even instantiate the C++ compute_*_launch_initial_state
    // dispatcher (saves a few microseconds and keeps the wire small).
    expect(body.launch_mode).toBeNull()
  })

  it('forwards launch_mode for a GROUND launch when a non-free launcher is picked (J-R7.21.21)', async () => {
    // F12 closure: Page 2.3's LauncherTypePicker writes launcher_type into a
    // ground launchMode. Pre-fix the store dropped the whole object (mode ===
    // 'ground'), so the archetype never reached the run. Now it forwards.
    const mission = useSimulationScenarioStore()
    mission.update({
      launchMode: {
        ...freshLaunchModeSpec(),
        mode: 'ground',
        launcher_type: 'rail',
      },
    })

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        preset: 'single_stage_tactical',
        duration: 0,
        steps: 0,
        final_time: 0,
        max_altitude: 0,
        flight_phase_final: 0,
        history: [],
      },
    } as never)

    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    const lm = body.launch_mode as LaunchModeSpec | null
    expect(lm).not.toBeNull()
    expect(lm!.mode).toBe('ground')
    expect(lm!.launcher_type).toBe('rail')
  })

  it('keeps launch_mode null for a GROUND launch with the free_body launcher (bit-exact legacy)', async () => {
    // free_body is the explicit "no constraint" choice — it must stay on the
    // legacy null path so fleet golden trajectories remain bit-exact.
    const mission = useSimulationScenarioStore()
    mission.update({
      launchMode: switchLauncherArchetype(freshLaunchModeSpec(), 'free_body'),
    })

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        preset: 'single_stage_tactical',
        duration: 0,
        steps: 0,
        final_time: 0,
        max_altitude: 0,
        flight_phase_final: 0,
        history: [],
      },
    } as never)

    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    expect(body.launch_mode).toBeNull()
  })

  it('passes the picker payload verbatim for an air-launch run', async () => {
    const mission = useSimulationScenarioStore()
    const air: LaunchModeSpec = {
      ...freshLaunchModeSpec(),
      mode: 'air',
      carrier_altitude_m: 8000,
      carrier_speed_mps: 300,
      carrier_pitch_deg: -5,
    }
    mission.update({ launchMode: air })

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        preset: 'single_stage_tactical',
        duration: 0,
        steps: 0,
        final_time: 0,
        max_altitude: 0,
        flight_phase_final: 0,
        history: [],
      },
    } as never)

    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    const lm = body.launch_mode as LaunchModeSpec | null
    expect(lm).not.toBeNull()
    expect(lm!.mode).toBe('air')
    expect(lm!.carrier_altitude_m).toBe(8000)
    expect(lm!.carrier_speed_mps).toBe(300)
    expect(lm!.carrier_pitch_deg).toBe(-5)
  })

  it('passes the picker payload verbatim for a ship-launch run', async () => {
    const mission = useSimulationScenarioStore()
    const ship: LaunchModeSpec = {
      ...freshLaunchModeSpec(),
      mode: 'ship',
      deck_altitude_m: 40,
      canister_eject_velocity_mps: 35,
      vessel_heading_deg: 90,
      launcher_elevation_deg: 88,
    }
    mission.update({ launchMode: ship })

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        preset: 'single_stage_tactical',
        duration: 0,
        steps: 0,
        final_time: 0,
        max_altitude: 0,
        flight_phase_final: 0,
        history: [],
      },
    } as never)

    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    const lm = body.launch_mode as LaunchModeSpec | null
    expect(lm).not.toBeNull()
    expect(lm!.mode).toBe('ship')
    expect(lm!.deck_altitude_m).toBe(40)
    expect(lm!.canister_eject_velocity_mps).toBe(35)
    expect(lm!.vessel_heading_deg).toBe(90)
    expect(lm!.launcher_elevation_deg).toBe(88)
  })
})
