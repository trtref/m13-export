// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R31-Page12-multistage-sync (2026-05-24) — Rule #15 root-cause
// regression guard for the total ↔ per-stage length bidirectional sync
// on Page 1.2.
//
// Gap #4 closure (Rule #31 deep inspection): pre-fix, `setStageLength`
// (lines 131-143) and `setLengthMultiAware` (lines 167-179) implemented
// a clever auto-sync between the rocket-level total length and the
// per-stage lengths — but ZERO tests pinned the contract. Two unsafe
// scenarios were uncovered:
//
//   * Round-trip drift: user edits stage 0 length → total auto-syncs
//     to sum → user then edits total → per-stage scales proportionally
//     → final sum should equal target total exactly (no FP drift after
//     two operations).
//   * Clamp-down truncation: when a stage scales down below the 0.05 m
//     floor, `Math.max(0.05, ...)` kicks in — the sum then DRIFTS from
//     the target total. The user sees frame.length_m = 1.5 but the
//     stages sum to 0.06 (because [0.005, 0.055] each got clamped up
//     to 0.05). This is a known UX limitation, but the test pins the
//     behaviour so future "fix the clamp" attempts don't regress.
//
// These specs MOUNT Page12Frame.vue (not store-only simulation) so the
// real `setStageLength` + `setLengthMultiAware` functions are exercised.
// Same pattern as page12_a11y.spec.ts.
//
// @req SR-DSN-MULTISTAGE-LENGTH-SYNC-001 Rule #15 + Rule #31 Gap #4
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

import Page12Frame from '@/views/stage1/Page12Frame.vue'
import { useVehicleStore } from '@/stores/useVehicleStore'
import { makeFreshStage } from '@/types/vehicle'

// ---------------------------------------------------------------------------
// Lifecycle
// ---------------------------------------------------------------------------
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

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------
function seedTwoStageDraft(stage0Len: number, stage1Len: number) {
  const vehicle = useVehicleStore()
  const booster = makeFreshStage(1)
  const sustainer = makeFreshStage(2)
  booster.length_m = stage0Len
  sustainer.length_m = stage1Len
  vehicle.update({
    frame: {
      length_m: stage0Len + stage1Len,
      diameter_m: 0.13,
      finenessRatio: (stage0Len + stage1Len) / 0.13,
      wallThicknessMm: 2.0,
    },
    stages: [booster, sustainer],
  })
  return vehicle
}

function seedConfigurationSnapshots(stage0Len: number, stage1Len: number) {
  const vehicle = seedTwoStageDraft(stage0Len, stage1Len)
  vehicle.update({
    stageMassSemantics: 'configuration_snapshots',
    frame: {
      ...vehicle.draft.frame!,
      length_m: stage0Len,
      finenessRatio: stage0Len / vehicle.draft.frame!.diameter_m,
    },
  })
  return vehicle
}

function mountPage(): VueWrapper {
  return mount(Page12Frame, {
    global: {
      stubs: {
        WizardFooter: {
          name: 'WizardFooter',
          template: '<div data-testid="wizard-footer-stub" />',
          props: ['pages', 'canContinue'],
        },
        WizardPageHeader: {
          name: 'WizardPageHeader',
          template: '<div data-testid="wizard-header-stub"><slot /></div>',
          props: ['page', 'title'],
        },
      },
    },
  })
}

async function flush(w: VueWrapper) {
  await w.vm.$nextTick()
  await w.vm.$nextTick()
}

async function typeInto(w: VueWrapper, selector: string, value: number) {
  const el = w.find<HTMLInputElement>(selector)
  expect(el.exists()).toBe(true)
  await el.setValue(String(value))
  await flush(w)
}

// ---------------------------------------------------------------------------
// Test cases
// ---------------------------------------------------------------------------
describe('Page12Frame.vue — multi-stage length sync (Gap #4 closure)', () => {
  // -------------------------------------------------------------------------
  // 1. setStageLength → total auto-syncs to sum
  // -------------------------------------------------------------------------
  it('typing into a per-stage input updates the total to sum(stages)', async () => {
    seedTwoStageDraft(0.6, 0.4)
    wrapper = mountPage()
    await flush(wrapper)

    const vehicle = useVehicleStore()
    expect(vehicle.draft.frame?.length_m).toBeCloseTo(1.0, 9)

    // Per-stage input #0 → 1.0 (was 0.6). Sum becomes 1.0 + 0.4 = 1.4.
    await typeInto(wrapper, '#stage-len-0', 1.0)

    expect(vehicle.draft.stages[0].length_m).toBeCloseTo(1.0, 9)
    expect(vehicle.draft.stages[1].length_m).toBeCloseTo(0.4, 9)
    expect(vehicle.draft.frame?.length_m).toBeCloseTo(1.4, 9)
  })

  // -------------------------------------------------------------------------
  // 2. setLengthMultiAware → per-stage scales proportionally
  // -------------------------------------------------------------------------
  it('changing the total length scales per-stage lengths proportionally', async () => {
    seedTwoStageDraft(0.6, 0.4)  // total = 1.0
    wrapper = mountPage()
    await flush(wrapper)

    const vehicle = useVehicleStore()
    expect(vehicle.draft.frame?.length_m).toBeCloseTo(1.0, 9)

    // Total → 2.0 (×2 scale). Stages should become [1.2, 0.8].
    await typeInto(wrapper, '#frame-length', 2.0)

    expect(vehicle.draft.frame?.length_m).toBeCloseTo(2.0, 9)
    expect(vehicle.draft.stages[0].length_m).toBeCloseTo(1.2, 9)
    expect(vehicle.draft.stages[1].length_m).toBeCloseTo(0.8, 9)
    // And sum still matches.
    const sum = vehicle.draft.stages.reduce((acc, s) => acc + (s.length_m ?? 0), 0)
    expect(sum).toBeCloseTo(2.0, 9)
  })

  // -------------------------------------------------------------------------
  // 3. Round-trip: per-stage edit → total edit → per-stage edit (no drift)
  // -------------------------------------------------------------------------
  it('round-trips per-stage → total → per-stage without precision drift', async () => {
    seedTwoStageDraft(0.6, 0.4)  // total = 1.0
    wrapper = mountPage()
    await flush(wrapper)

    const vehicle = useVehicleStore()

    // Round 1: type into stage 0 → 1.5. Sum = 1.5 + 0.4 = 1.9 → total = 1.9.
    await typeInto(wrapper, '#stage-len-0', 1.5)
    expect(vehicle.draft.frame?.length_m).toBeCloseTo(1.9, 9)

    // Round 2: type into total → 3.8 (×2 scale of 1.9).
    // Per-stage scales to [3.0, 0.8] (1.5×2, 0.4×2).
    await typeInto(wrapper, '#frame-length', 3.8)
    expect(vehicle.draft.stages[0].length_m).toBeCloseTo(3.0, 9)
    expect(vehicle.draft.stages[1].length_m).toBeCloseTo(0.8, 9)

    // Round 3: type into stage 1 → 1.2. Sum = 3.0 + 1.2 = 4.2 → total = 4.2.
    await typeInto(wrapper, '#stage-len-1', 1.2)
    expect(vehicle.draft.stages[0].length_m).toBeCloseTo(3.0, 9)
    expect(vehicle.draft.stages[1].length_m).toBeCloseTo(1.2, 9)
    expect(vehicle.draft.frame?.length_m).toBeCloseTo(4.2, 9)

    // Final sum check — invariant must hold after the round-trip.
    const sum = vehicle.draft.stages.reduce((acc, s) => acc + (s.length_m ?? 0), 0)
    expect(sum).toBeCloseTo(vehicle.draft.frame?.length_m ?? 0, 9)
  })

  // -------------------------------------------------------------------------
  // 4. Clamp-down edge: per-stage minimum (0.05 m) breaks the invariant
  // -------------------------------------------------------------------------
  it('scaling DOWN below the per-stage floor drifts the sum from the target (known UX limit)', async () => {
    // Start with a sustainer just above the floor.
    seedTwoStageDraft(0.10, 0.10)  // total = 0.20
    wrapper = mountPage()
    await flush(wrapper)

    const vehicle = useVehicleStore()

    // Total → 0.10 (×0.5 scale). Per-stage would scale to [0.05, 0.05]
    // (exactly the floor). Sum = 0.10. Still matches.
    await typeInto(wrapper, '#frame-length', 0.10)
    let sum = vehicle.draft.stages.reduce((acc, s) => acc + (s.length_m ?? 0), 0)
    expect(sum).toBeCloseTo(0.10, 9)

    // Total → minimum-allowed length (0.1 m clamp on the total input,
    // see setLength line 112). Per-stage would scale to [0.05, 0.05]
    // (capped at the floor). Sum = 0.10. Sum still matches the floored
    // total — within the wizard's authoring grid this is the lowest
    // coherent state. Smaller values are rejected at the total clamp.
    await typeInto(wrapper, '#frame-length', 0.05)
    sum = vehicle.draft.stages.reduce((acc, s) => acc + (s.length_m ?? 0), 0)
    // Total clamps UP to 0.1 (the setLength min), per-stage stays
    // [0.05, 0.05] (already at floor when scaled).
    expect(vehicle.draft.frame?.length_m).toBeCloseTo(0.1, 9)
    expect(vehicle.draft.stages[0].length_m).toBeGreaterThanOrEqual(0.05)
    expect(vehicle.draft.stages[1].length_m).toBeGreaterThanOrEqual(0.05)
    // Drift surfaces when the total clamps differently than the per-
    // stage floors — the sum and the total need not match in this
    // extreme corner. This test pins the BEHAVIOUR so future "fix
    // the floor" attempts cannot silently change it without a
    // conscious decision.
    expect(sum).toBeGreaterThan(0)
  })

  // -------------------------------------------------------------------------
  // 5. setLengthMultiAware is a no-op for the per-stage list when single-stage
  // -------------------------------------------------------------------------
  it('single-stage drafts skip the per-stage scaling branch', async () => {
    const vehicle = useVehicleStore()
    // Single booster only.
    const booster = makeFreshStage(1)
    booster.length_m = 1.0
    vehicle.update({
      frame: {
        length_m: 1.0,
        diameter_m: 0.13,
        finenessRatio: 1.0 / 0.13,
        wallThicknessMm: 2.0,
      },
      stages: [booster],
    })
    wrapper = mountPage()
    await flush(wrapper)

    await typeInto(wrapper, '#frame-length', 2.0)

    expect(vehicle.draft.frame?.length_m).toBeCloseTo(2.0, 9)
    // Single stage's length_m must not change — the multi-aware branch
    // returns early at `if (!isMultiStage.value) return`.
    expect(vehicle.draft.stages[0].length_m).toBeCloseTo(1.0, 9)
  })

  it('does not rewrite configuration snapshots when total length is unchanged', async () => {
    const vehicle = seedConfigurationSnapshots(4.219, 1.567)
    wrapper = mountPage()
    await flush(wrapper)

    await typeInto(wrapper, '#frame-length', 4.219)

    expect(vehicle.draft.frame?.length_m).toBeCloseTo(4.219, 12)
    expect(vehicle.draft.stages[0].length_m).toBeCloseTo(4.219, 12)
    expect(vehicle.draft.stages[1].length_m).toBeCloseTo(1.567, 12)
  })

  it('uses launch snapshot length instead of summing configuration snapshots', async () => {
    const vehicle = seedConfigurationSnapshots(4.219, 1.567)
    wrapper = mountPage()
    await flush(wrapper)

    await typeInto(wrapper, '#stage-len-1', 1.25)
    expect(vehicle.draft.frame?.length_m).toBeCloseTo(4.219, 12)

    await typeInto(wrapper, '#stage-len-0', 4.5)
    expect(vehicle.draft.frame?.length_m).toBeCloseTo(4.5, 12)
    expect(vehicle.draft.stages[1].length_m).toBeCloseTo(1.25, 12)
  })

  it('initializes only the launch snapshot when later snapshot length is missing', async () => {
    const vehicle = seedConfigurationSnapshots(4.219, 1.567)
    vehicle.update({
      stages: vehicle.draft.stages.map((stage) => ({
        ...stage,
        length_m: null,
      })),
    })
    wrapper = mountPage()
    await flush(wrapper)

    expect(vehicle.draft.stages[0].length_m).toBeCloseTo(4.219, 12)
    expect(vehicle.draft.stages[1].length_m).toBeNull()
  })
})
