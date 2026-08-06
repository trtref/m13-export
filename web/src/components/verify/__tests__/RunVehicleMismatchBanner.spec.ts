// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
// web/src/components/verify/__tests__/RunVehicleMismatchBanner.spec.ts
//
// Rule #89 founding mount tests — RunVehicleMismatchBanner component
// contract. Closes F-EXPERT-D4: «operator switches Vehicle A → Vehicle B
// between Run and Sign; runResultIsStale (Rule #73) is blind because it
// checks version-bump on the SAME vehicle; the Rule #75 source indicator
// identifies the run but does not compare it
// against the current vehicle's UUID; operator silently signs Vehicle
// A's KPIs as if they were Vehicle B's».
//
// Founded J-EXPERT-D4.RULE89 (2026-06-05).
//
// Contract beats locked here:
//   1. No snapshot       → banner renders nothing (no false positive)
//   2. Snapshot + null id → banner renders nothing (legacy sandbox path)
//   3. Snapshot + matching id → banner renders nothing (the happy path)
//   4. Snapshot + mismatched id → banner FIRES with all 5 disclosure
//      elements: rule-89 tag, CRITICAL severity, title, side-by-side
//      UUIDs, re-run button.
//   5. Vehicle display name surfacing — when the wizard's draft has a
//      `meta.displayName`, the banner says "switched to AIM-9 Lite"
//      instead of "switched to a different vehicle".
//   6. Re-run button emits the `re-run` event (the parent routes the
//      operator to Page 4.1; the banner is a signal, not a router).
//   7. Accessibility — role="alert" + aria-live="assertive" so screen
//      readers announce immediately (louder than Rule #73's
//      role="status" + aria-live="polite" — vehicle SWITCH is direr
//      than version bump).
//   8. Both truncated and full UUIDs are present — short for display,
//      full in `title=` for copy-paste-debug.

import { beforeEach, describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

import RunVehicleMismatchBanner from '@/components/verify/RunVehicleMismatchBanner.vue'
import { useSimStore } from '@/stores/useSimStore'
import { useVehicleStore } from '@/stores/useVehicleStore'

beforeEach(() => {
  // Vehicle store hydrates `serverId` + the draft from localStorage on
  // create; we MUST clear it BEFORE swapping pinia or each test inherits
  // the previous test's vehicle identity / displayName.
  try {
    localStorage.clear()
  } catch {
    /* jsdom noop */
  }
  setActivePinia(createPinia())
})

/**
 * Seed `useSimStore.lastRunSnapshot` directly with the 4 fields the
 * Rule #73/#75/#89 banners read. Using the public `update()` API would
 * require a real Run round-trip; we want a focused unit test.
 */
function seedSnapshot(opts: {
  vehicleIdAtRun?: string | null
  vehicleVersionAtRun?: number | null
  missionVersionAtRun?: number | null
  requestHash?: string
  capturedAt?: string
}): void {
  const sim = useSimStore()
  // The internal ref shape mirrors `RunSnapshotState` in useSimStore.ts.
  // We mutate via the store's exposed `lastRunSnapshot` (which is a
  // `Ref` re-exported in the store's return object).
  sim.lastRunSnapshot = {
    requestHash: opts.requestHash ?? 'sha256-test-hash-1234567890abcdef',
    vehicleVersionAtRun: opts.vehicleVersionAtRun ?? null,
    missionVersionAtRun: opts.missionVersionAtRun ?? null,
    capturedAt: opts.capturedAt ?? '2026-06-05T07:00:00Z',
    vehicleIdAtRun: opts.vehicleIdAtRun ?? null,
  }
}

/**
 * Seed `useVehicleStore.serverId` to a specific UUID via Pinia's
 * `$patch` API. We bypass the full create-vehicle flow because we
 * only need the identity field for the Rule #89 mismatch check.
 *
 * Pinia setup stores auto-unwrap refs on access (`vehicle.serverId`
 * returns the string, not the Ref). `$patch({serverId: ...})` is the
 * canonical mutator that goes through Pinia's reactive proxy.
 */
function seedVehicleServerId(id: string | null): void {
  const vehicle = useVehicleStore()
  vehicle.$patch({ serverId: id })
}

/**
 * Seed the vehicle's display name (the wizard's `meta.displayName`).
 * Used so the banner can say "switched to AIM-9 Lite" instead of
 * "switched to a different vehicle".
 */
function seedVehicleDisplayName(name: string | null): void {
  const vehicle = useVehicleStore()
  if (!vehicle.draft) return
  // The canonical VehicleDraft display field is the flat `name` (20 call
  // sites across the app); the banner's `currentVehicleName` reads
  // `draft.name`. (Pre-fix this helper injected a fictional
  // `meta.displayName` that the real flat draft type never carries, so
  // the banner silently showed no rocket name in production.)
  vehicle.update({ name: name ?? '' } as Record<string, unknown>)
}

const RUN_VEHICLE_UUID = 'abc12345-aaaa-bbbb-cccc-111111111111'
const CURRENT_VEHICLE_UUID_DIFFERENT = 'xyz98765-zzzz-yyyy-xxxx-222222222222'

describe('RunVehicleMismatchBanner — Rule #89 self-hide gate', () => {
  it('renders NOTHING when there is no snapshot (no run yet)', () => {
    // sim.lastRunSnapshot stays null; nothing to mismatch against.
    const w = mount(RunVehicleMismatchBanner)
    expect(w.find('[data-rule-89-mismatch]').exists()).toBe(false)
  })

  it('renders NOTHING when snapshot has no vehicleIdAtRun (legacy sandbox path)', () => {
    seedSnapshot({ vehicleIdAtRun: null })
    seedVehicleServerId(CURRENT_VEHICLE_UUID_DIFFERENT)
    const w = mount(RunVehicleMismatchBanner)
    expect(w.find('[data-rule-89-mismatch]').exists()).toBe(false)
  })

  it('renders NOTHING when current vehicle has no serverId (fresh wizard)', () => {
    seedSnapshot({ vehicleIdAtRun: RUN_VEHICLE_UUID })
    // No seedVehicleServerId — store's serverId stays null.
    const w = mount(RunVehicleMismatchBanner)
    expect(w.find('[data-rule-89-mismatch]').exists()).toBe(false)
  })

  it('renders NOTHING when the UUIDs match (the happy path)', () => {
    seedSnapshot({ vehicleIdAtRun: RUN_VEHICLE_UUID })
    seedVehicleServerId(RUN_VEHICLE_UUID)
    const w = mount(RunVehicleMismatchBanner)
    expect(w.find('[data-rule-89-mismatch]').exists()).toBe(false)
  })
})

describe('RunVehicleMismatchBanner — Rule #89 mismatch detection', () => {
  it('FIRES when snapshot UUID != current vehicle serverId', () => {
    seedSnapshot({ vehicleIdAtRun: RUN_VEHICLE_UUID })
    seedVehicleServerId(CURRENT_VEHICLE_UUID_DIFFERENT)
    const w = mount(RunVehicleMismatchBanner)
    expect(w.find('[data-rule-89-mismatch]').exists()).toBe(true)
  })

  it('declares CRITICAL severity in the banner header', () => {
    seedSnapshot({ vehicleIdAtRun: RUN_VEHICLE_UUID })
    seedVehicleServerId(CURRENT_VEHICLE_UUID_DIFFERENT)
    const w = mount(RunVehicleMismatchBanner)
    const html = w.html()
    expect(html).toContain('rule-89')
    expect(html).toContain('CRITICAL')
  })

  it('shows the run vehicle UUID truncated to 8 chars', () => {
    seedSnapshot({ vehicleIdAtRun: RUN_VEHICLE_UUID })
    seedVehicleServerId(CURRENT_VEHICLE_UUID_DIFFERENT)
    const w = mount(RunVehicleMismatchBanner)
    const runId = w.find('[data-testid="run-vehicle-mismatch-run-id"]')
    expect(runId.exists()).toBe(true)
    // 8-char prefix + ellipsis — operator can scan the prefix easily,
    // full UUID stays in the DOM via title= for copy-paste-debug.
    expect(runId.text()).toBe('abc12345…')
    expect(runId.attributes('title')).toBe(RUN_VEHICLE_UUID)
  })

  it('shows the current vehicle UUID truncated to 8 chars', () => {
    seedSnapshot({ vehicleIdAtRun: RUN_VEHICLE_UUID })
    seedVehicleServerId(CURRENT_VEHICLE_UUID_DIFFERENT)
    const w = mount(RunVehicleMismatchBanner)
    const currentId = w.find('[data-testid="run-vehicle-mismatch-current-id"]')
    expect(currentId.exists()).toBe(true)
    expect(currentId.text()).toBe('xyz98765…')
    expect(currentId.attributes('title')).toBe(CURRENT_VEHICLE_UUID_DIFFERENT)
  })

  it('places BOTH UUIDs side-by-side (operator does not mentally diff)', () => {
    seedSnapshot({ vehicleIdAtRun: RUN_VEHICLE_UUID })
    seedVehicleServerId(CURRENT_VEHICLE_UUID_DIFFERENT)
    const w = mount(RunVehicleMismatchBanner)
    // Both badges MUST be present in the same banner — the whole point
    // of Rule #89 is making the comparison visual, not mental.
    expect(
      w.find('[data-testid="run-vehicle-mismatch-run-id"]').exists(),
    ).toBe(true)
    expect(
      w.find('[data-testid="run-vehicle-mismatch-current-id"]').exists(),
    ).toBe(true)
  })

  it('shorter UUIDs (< 8 chars) are shown verbatim (no fake ellipsis)', () => {
    seedSnapshot({ vehicleIdAtRun: 'abc1234' }) // 7 chars
    seedVehicleServerId('xyz') // 3 chars
    const w = mount(RunVehicleMismatchBanner)
    expect(w.find('[data-testid="run-vehicle-mismatch-run-id"]').text()).toBe('abc1234')
    expect(w.find('[data-testid="run-vehicle-mismatch-current-id"]').text()).toBe('xyz')
  })
})

describe('RunVehicleMismatchBanner — Rule #89 vehicle name surfacing', () => {
  it('uses the wizard display name in the detail message', () => {
    seedSnapshot({ vehicleIdAtRun: RUN_VEHICLE_UUID })
    seedVehicleServerId(CURRENT_VEHICLE_UUID_DIFFERENT)
    seedVehicleDisplayName('AIM-9 Lite')
    const w = mount(RunVehicleMismatchBanner)
    const detail = w.find('[data-testid="run-vehicle-mismatch-detail"]')
    expect(detail.text()).toContain('AIM-9 Lite')
    // The phrase "different rocket" appears even with a display name —
    // the operator should know the run was for some OTHER rocket.
    expect(detail.text()).toContain('different rocket')
  })

  it('shows a name on the Re-run button when available', () => {
    seedSnapshot({ vehicleIdAtRun: RUN_VEHICLE_UUID })
    seedVehicleServerId(CURRENT_VEHICLE_UUID_DIFFERENT)
    seedVehicleDisplayName('Qabthah2')
    const w = mount(RunVehicleMismatchBanner)
    const btn = w.find('[data-testid="run-vehicle-mismatch-rerun"]')
    expect(btn.exists()).toBe(true)
    expect(btn.text()).toContain('Qabthah2')
  })

  it('falls back to generic phrasing when no display name', () => {
    seedSnapshot({ vehicleIdAtRun: RUN_VEHICLE_UUID })
    seedVehicleServerId(CURRENT_VEHICLE_UUID_DIFFERENT)
    // No seedVehicleDisplayName — fall through to the default copy.
    const w = mount(RunVehicleMismatchBanner)
    const detail = w.find('[data-testid="run-vehicle-mismatch-detail"]')
    expect(detail.text()).toContain('different vehicle')
    const btn = w.find('[data-testid="run-vehicle-mismatch-rerun"]')
    expect(btn.text()).toContain('current vehicle')
  })

  it('falls back to generic phrasing when displayName is empty string', () => {
    seedSnapshot({ vehicleIdAtRun: RUN_VEHICLE_UUID })
    seedVehicleServerId(CURRENT_VEHICLE_UUID_DIFFERENT)
    seedVehicleDisplayName('   ')
    const w = mount(RunVehicleMismatchBanner)
    expect(
      w.find('[data-testid="run-vehicle-mismatch-detail"]').text(),
    ).toContain('different vehicle')
  })
})

describe('RunVehicleMismatchBanner — Rule #89 operator action', () => {
  it('emits `re-run` event when the operator clicks the button', async () => {
    seedSnapshot({ vehicleIdAtRun: RUN_VEHICLE_UUID })
    seedVehicleServerId(CURRENT_VEHICLE_UUID_DIFFERENT)
    const w = mount(RunVehicleMismatchBanner)
    await w.find('[data-testid="run-vehicle-mismatch-rerun"]').trigger('click')
    expect(w.emitted('re-run')).toHaveLength(1)
  })

  it('Re-run button has button type "button" (prevents form submit)', () => {
    seedSnapshot({ vehicleIdAtRun: RUN_VEHICLE_UUID })
    seedVehicleServerId(CURRENT_VEHICLE_UUID_DIFFERENT)
    const w = mount(RunVehicleMismatchBanner)
    expect(
      w.find('[data-testid="run-vehicle-mismatch-rerun"]').attributes('type'),
    ).toBe('button')
  })
})

describe('RunVehicleMismatchBanner — Rule #89 accessibility', () => {
  it('carries role="alert" (assertive announcement)', () => {
    seedSnapshot({ vehicleIdAtRun: RUN_VEHICLE_UUID })
    seedVehicleServerId(CURRENT_VEHICLE_UUID_DIFFERENT)
    const w = mount(RunVehicleMismatchBanner)
    const region = w.find('[data-rule-89-mismatch]')
    expect(region.attributes('role')).toBe('alert')
  })

  it('carries aria-live="assertive" (immediate screen-reader announce)', () => {
    seedSnapshot({ vehicleIdAtRun: RUN_VEHICLE_UUID })
    seedVehicleServerId(CURRENT_VEHICLE_UUID_DIFFERENT)
    const w = mount(RunVehicleMismatchBanner)
    expect(
      w.find('[data-rule-89-mismatch]').attributes('aria-live'),
    ).toBe('assertive')
  })

  it('carries an aria-label describing the situation', () => {
    seedSnapshot({ vehicleIdAtRun: RUN_VEHICLE_UUID })
    seedVehicleServerId(CURRENT_VEHICLE_UUID_DIFFERENT)
    const w = mount(RunVehicleMismatchBanner)
    expect(
      w.find('[data-rule-89-mismatch]').attributes('aria-label'),
    ).toBeTruthy()
  })

  it('accepts a custom title via prop', () => {
    seedSnapshot({ vehicleIdAtRun: RUN_VEHICLE_UUID })
    seedVehicleServerId(CURRENT_VEHICLE_UUID_DIFFERENT)
    const w = mount(RunVehicleMismatchBanner, {
      props: { title: 'RUN-VEHICLE MISMATCH — DO NOT SIGN' },
    })
    expect(
      w.find('[data-testid="run-vehicle-mismatch-title"]').text(),
    ).toBe('RUN-VEHICLE MISMATCH — DO NOT SIGN')
  })
})
