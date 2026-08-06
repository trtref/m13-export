// SPDX-License-Identifier: Apache-2.0
//
// G2 closure (Rule #41 Physical-Quantity Handoff Continuity) —
// vehicle.draft.family (Page 1.0 establisher) → RunRequest.launch_pitch_deg
// (Stage 4 commander, family-default fallback path).
//
// Background
// ----------
// `useSimStore.startMockRun()` resolves the launch pitch angle in
// strict priority order:
//
//   1. Stage 2.3 manual tower `launchSetup.elevation_deg`
//      → continuous handoff `launch-attitude-to-boost-guidance`
//      (already registered in QUANTITY_HANDOFF.yaml).
//   2. **Family default** via `_familyLaunchAngle(vehicle.draft.family)` →
//      `getDefaultLaunchAngleDeg` → `PROFILE_TO_LAUNCH_ANGLE_DEG[profile]`.
//      THIS file owns the test evidence for that third fallback — the
//      Page 1.0 → Stage 4 handoff that was previously unregistered.
//
// The companion `launch_setup_attitude_wireup.spec.ts` proves the
// Stage 2.3 branch; this file proves the Page 1.0 family fallback branch
// fires when that upstream command is absent
// (the most common path for a fresh draft: operator picks a family,
// hits "Simulate" without touching the mission wizard).
//
// Per-family expectations (from PROFILE_TO_LAUNCH_ANGLE_DEG +
// FAMILY_TO_PROFILE in familyDesignProfile.ts):
//
//   * `tactical_ballistic_missile` → vertical    → 90°
//   * `hypersonic_glide_vehicle`   → glide       → 90° (boost-phase preview)
//   * `surface_to_air_atbm`        → high-angle  → 60°
//   * `single_stage_tactical`      → mid-angle   → 45°
//   * `anti_tank_atgm`             → horizontal  →  5°
//   * `cruise_missile`             → horizontal  →  5°
//   * `null` (no family picked)    → legacy      → 90°
//
// If a future refactor breaks the family → launch angle chain — by
// renaming `_familyLaunchAngle`, hardcoding a constant in
// `effLaunchPitchDeg`, or deleting the PROFILE_TO_LAUNCH_ANGLE_DEG
// map — these tests fail at PR time instead of in the operator's
// browser when an ATGM launches vertically into nothing.
//
// @req SR-DSN-FAMILY-PROFILE-001 Rule #41 cross-page handoff continuity
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

import { api } from '../../api/client'
import { useSimStore } from '../useSimStore'
import { useVehicleStore } from '../useVehicleStore'
import { useSimulationScenarioStore } from '../useSimulationScenarioStore'
import type { VehicleFamily } from '@/types/vehicle'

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

function lastPostBody(spy: { mock: { calls: unknown[][] } }): Record<string, unknown> {
  const calls = spy.mock.calls
  return (calls[calls.length - 1] as unknown as [string, Record<string, unknown>])[1]
}

// Pre-conditions for the family-fallback branch:
//   * NO `launchSetup` written → Stage 2.3 path skipped.
//   * vehicle.draft.family pinned to the family under test.
// With both upstream branches absent, `effLaunchPitchDeg` MUST come from
// `_familyLaunchAngle(vehicle.draft.family)`.
async function runWithFamily(family: VehicleFamily | null) {
  const vehicle = useVehicleStore()
  // Setting `family: null` via `update()` is a no-op on the typed surface
  // (the field is `VehicleFamily | null` so `null` is permitted); we
  // only call `update({ family })` when the test specifies a concrete
  // family. The fresh draft already starts with `family: null`.
  if (family != null) {
    vehicle.update({ family })
  }
  // Sanity: confirm the upstream command is absent so the assertion
  // below truly exercises the fallback branch.
  const mission = useSimulationScenarioStore()
  expect(mission.draft.launchSetup).toBeNull()

  const spy = vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse() as never)
  await useSimStore().startMockRun()
  return lastPostBody(spy).launch_pitch_deg as number
}

describe('vehicle.draft.family → launch_pitch_deg fallback (G2 / Rule #41)', () => {
  // ── Per-mission-profile coverage (one test per profile) ────────
  // Each profile is represented by one canonical family from
  // FAMILY_TO_PROFILE. If the profile→angle map drifts (e.g. a
  // typo flips horizontal from 5° to 50°), the failing test names
  // the family that broke + the expected vs. observed angle.

  it('vertical profile (tactical_ballistic_missile) → 90°', async () => {
    const pitch = await runWithFamily('tactical_ballistic_missile')
    expect(pitch).toBeCloseTo(90, 6)
  })

  it('glide profile (hypersonic_glide_vehicle) → 90° (boost-phase)', async () => {
    const pitch = await runWithFamily('hypersonic_glide_vehicle')
    expect(pitch).toBeCloseTo(90, 6)
  })

  it('high-angle profile (surface_to_air_atbm / SAM) → 60°', async () => {
    const pitch = await runWithFamily('surface_to_air_atbm')
    expect(pitch).toBeCloseTo(60, 6)
  })

  it('mid-angle profile (single_stage_tactical / artillery) → 45°', async () => {
    const pitch = await runWithFamily('single_stage_tactical')
    expect(pitch).toBeCloseTo(45, 6)
  })

  it('horizontal profile (anti_tank_atgm) → 5°', async () => {
    const pitch = await runWithFamily('anti_tank_atgm')
    expect(pitch).toBeCloseTo(5, 6)
  })

  it('horizontal profile (cruise_missile) → 5°', async () => {
    // A second horizontal-family probe so a regression that only
    // breaks one canonical family in the horizontal bucket (vs the
    // shared profile map) still trips a test.
    const pitch = await runWithFamily('cruise_missile')
    expect(pitch).toBeCloseTo(5, 6)
  })

  it('null family (fresh draft, no picker yet) → 90° (legacy bit-exact)', async () => {
    // `freshVehicleDraft()` leaves family null. Pre-J-R7.7.5.8 the
    // wizard always launched vertically; the fallback preserves
    // that behaviour so a brand-new draft stays bit-exact with the
    // pre-family-aware build (Rule #20).
    const pitch = await runWithFamily(null)
    expect(pitch).toBeCloseTo(90, 6)
  })

  // ── Precedence: Stage 2.3 manual tower wins over family default ──
  //
  // The fallback is the THIRD branch. If the operator types an
  // attitude on Page 2.3, the family default must NOT win — this
  // test locks the "family is ONLY a fallback" semantics so a
  // future refactor that promotes the family default above the
  // operator's manual entry fails here.
  it('Stage 2.3 manual tower overrides the family default (family is fallback only)', async () => {
    const mission = useSimulationScenarioStore()
    const vehicle = useVehicleStore()
    vehicle.update({ family: 'anti_tank_atgm' }) // family default = 5°
    mission.update({
      launchSetup: {
        elevation_deg: 60, // 90 − 30 = 60° from horizon
        azimuth_mode: 'manual',
        azimuth_deg: 90,
        window_start: null,
        window_end: null,
      },
    })
    const spy = vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse() as never)
    await useSimStore().startMockRun()
    const body = lastPostBody(spy)
    // The family default of 5° MUST lose to the operator's manual 60°.
    expect(body.launch_pitch_deg as number).toBeCloseTo(60, 6)
  })
})
