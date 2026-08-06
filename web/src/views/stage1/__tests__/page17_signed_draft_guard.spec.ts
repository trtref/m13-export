// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.31.35 Gap E closure (2026-05-25) — focused regression guard for
// Page 1.7's hidden auto-mutation function: the `spinBodyDiameter`
// sync watcher. Mirrors Page 1.2's `page12_cg_authored_guard.spec.ts`
// pattern (Rule #31 Gap #4 closure) — a dedicated spec that locks
// the lifecycle + bail conditions of one specific watcher, separate
// from the a11y suite's generic signed-draft coverage.
//
// Background:
// -----------
// Page17Aerodynamics.vue:102-117 contains a `watch(() => frame.diameter_m)`
// that AUTO-SYNCS `aerodynamics.spinBodyDiameterM` with the frame's
// diameter — but only when `stabilizationMode !== 'spin'`. Once the
// operator switches to spin mode, the auto-sync STOPS so a hand-typed
// diameter is not silently overwritten by a later Page 1.2 frame edit.
// This is the direct analog of Page 1.2's `_scaleCgToNewLength` +
// `cgAuthored` guard: a hidden state-mutation that respects an
// "operator-authored" semantic.
//
// Three lifecycle states + four bail conditions to lock:
//
//   State A — fresh draft, mode='fin'      → watcher fires, diameter syncs
//   State B — fresh draft, mode='spin'     → watcher bails (Rule #31 Gap #4 analog)
//   State C — signed draft                 → watcher bails (Gap C closure)
//   Bail 1  — vehicle.draft.aerodynamics is null → bail
//   Bail 2  — newDiam is null                    → bail (no-op)
//   Bail 3  — stabilizationMode === 'spin'      → bail (operator-authored)
//   Bail 4  — isSigned.value === true           → bail (J-R7.31.33 closure)
//
// And the store-layer backstop (J-R7.31.5):
//   * Even if the Vue gate were silently removed, `vehicle.update()`
//     would reject the patch on a signed draft (defense-in-depth).
//
// Pattern parity with Page 1.2:
//   * page12_cg_authored_guard.spec.ts — lifecycle of `cgAuthored` flag
//     + behaviour of `_scaleCgToNewLength` under the flag's 2 values.
//   * page17_signed_draft_guard.spec.ts (this file) — lifecycle of the
//     `stabilizationMode === 'spin'` "authored" semantic + behaviour
//     of the diameter-sync watcher under all 3 lifecycle states.
//
// The a11y spec (`page17_a11y.spec.ts`) covers the BROADER signed-
// draft guard (every input + button + the CardPicker). This spec is
// the FOCUSED counterpart that drills into the one specific
// mutation invariant — same pattern Page 1.2 uses for cgAuthored.
//
// @req SR-DSN-A11Y-LIVE-FEEDBACK-001 Rule #5 + Rule #15 + Rule #31 Gap E
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

import Page17Aerodynamics from '@/views/stage1/Page17Aerodynamics.vue'
import { useVehicleStore } from '@/stores/useVehicleStore'
import type { AerodynamicsSpec } from '@/types/vehicle'

// ---------------------------------------------------------------------------
// Lifecycle (matches page17_a11y.spec.ts + page12_cg_authored_guard.spec.ts)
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

function mountPage(): VueWrapper {
  // Same stub set as page17_a11y.spec.ts so the test stays focused on
  // the watcher behaviour. CardPicker stub renders the selected mode
  // back via a data attribute so we can assert mode transitions.
  wrapper = mount(Page17Aerodynamics, {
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
        StageTabPicker: {
          name: 'StageTabPicker',
          template: '<div data-testid="stage-tab-picker-stub" />',
          props: ['modelValue', 'stages', 'authoredFlags', 'subLabels'],
          emits: ['update:modelValue'],
        },
        PageDiffPanel: {
          name: 'PageDiffPanel',
          template: '<div data-testid="page-diff-panel-stub" />',
          props: ['pagePrefix'],
        },
        PerStageWipBanner: {
          name: 'PerStageWipBanner',
          template: '<div v-if="show" :data-testid="testId"><slot /></div>',
          props: ['show', 'testId'],
        },
        CardPicker: {
          name: 'CardPicker',
          template: '<div data-testid="stabilization-card-picker" :data-selected="selected" />',
          props: ['items', 'selected', 'disabled', 'disabledTooltip', 'columns', 'readOnlyDisabled'],
          emits: ['select'],
        },
        ModifiedBadge: {
          name: 'ModifiedBadge',
          template: '<div><slot /></div>',
          props: ['fieldPath', 'label', 'formatter', 'placement'],
        },
      },
    },
  })
  return wrapper
}

async function flush(w: VueWrapper) {
  await w.vm.$nextTick()
  await w.vm.$nextTick()
}

/**
 * Seed a frame with a known diameter + an aero block that picks the
 * supplied stabilizationMode. Mirrors `page12_cg_authored_guard.spec.ts
 * ::seedDraft` shape.
 */
function seedDraft(
  vehicle: ReturnType<typeof useVehicleStore>,
  opts: {
    initialDiameterM?: number
    initialSpinDiameterM?: number
    stabilizationMode?: AerodynamicsSpec['stabilizationMode']
  } = {},
) {
  const {
    initialDiameterM = 0.13,
    initialSpinDiameterM = 0.13,
    stabilizationMode = 'fin',
  } = opts
  vehicle.update({
    frame: {
      length_m: 1.0,
      diameter_m: initialDiameterM,
      finenessRatio: 1.0 / initialDiameterM,
      wallThicknessMm: 2.0,
    },
    aerodynamics: {
      preset: 'tactical-tail',
      csvFilename: null,
      csvGrid: null,
      aeroTableOverrides: null,
      caMultiplier: 1.0,
      enableHighMachCorrections: false,
      highMachConeHalfAngleDeg: 12.0,
      stabilizationMode,
      initialSpinRateRadS: 0.0,
      spinBodyDiameterM: initialSpinDiameterM,
      spinMagnusCoefficient: 0.30,
      spinRollingDampingCoefficient: -0.001,
    },
  })
}

// ===========================================================================
// SECTION 1 — Lifecycle of the "spin mode authored" semantic
// ===========================================================================
//
// Direct analog of Page 1.2's "cgAuthored flag lifecycle" suite.
// The semantic here is `stabilizationMode === 'spin'` — when the
// operator flips to spin, they have implicitly "authored" the spin
// diameter and the auto-sync must respect that.
// ===========================================================================

describe('"spin mode authored" semantic — lifecycle', () => {
  it('fresh draft does NOT auto-seed aerodynamics (Rule #94 — no default data on mount)', async () => {
    // J-R7.RULE94.BLANK Phase C (2026-06-07) — the mount-time auto-seed
    // watchEffect was REMOVED at the operator's explicit request
    // («لا اريد ان تظهر اي بيانات افتراضية نهائيا»). A fresh draft now lands on
    // Page 1.7 with `aerodynamics === null` until the operator clicks the
    // explicit empty-state "initialise" button (`initializeAero()`); the
    // default it then writes uses stabilizationMode 'fin'
    // (buildDefaultAerodynamics). This asserts the no-fabricated-default
    // contract, not the removed auto-seed.
    const w = mountPage()
    await flush(w)
    const vehicle = useVehicleStore()
    expect(vehicle.draft.aerodynamics).toBeNull()
  })

  it('switching to spin mode is the "authored" trigger', async () => {
    const w = mountPage()
    await flush(w)
    const vehicle = useVehicleStore()
    vehicle.update({
      aerodynamics: {
        ...vehicle.draft.aerodynamics!,
        stabilizationMode: 'spin',
      },
    })
    await flush(w)
    expect(vehicle.draft.aerodynamics!.stabilizationMode).toBe('spin')
  })
})

// ===========================================================================
// SECTION 2 — Diameter-sync watcher behaviour
// ===========================================================================
//
// Direct analog of Page 1.2's "_scaleCgToNewLength behaviour" suite.
// The watcher at Page17Aerodynamics.vue:102-117 syncs
// `spinBodyDiameterM` with `frame.diameter_m` UNDER specific
// conditions. The 5 tests below lock every state + bail path.
// ===========================================================================

describe('spinBodyDiameter sync watcher — behaviour (Page 1.7 Rule #31 Gap E)', () => {
  it('auto-syncs diameter when mode=fin + unsigned (legacy heuristic path)', async () => {
    // State A: the watcher must fire and spin diameter must track
    // the frame diameter when the operator has NOT entered spin mode
    // (the "no operator authoring yet" case).
    const w = mountPage()
    await flush(w)
    const vehicle = useVehicleStore()
    seedDraft(vehicle, {
      initialDiameterM: 0.13,
      initialSpinDiameterM: 0.13,
      stabilizationMode: 'fin',
    })
    await flush(w)
    // Change the frame diameter.
    vehicle.update({
      frame: {
        length_m: 1.0,
        diameter_m: 0.250,
        finenessRatio: 1.0 / 0.250,
        wallThicknessMm: 2.0,
      },
    })
    await flush(w)
    // Spin diameter should have auto-synced to the new frame value.
    expect(vehicle.draft.aerodynamics!.spinBodyDiameterM).toBeCloseTo(0.250, 6)
  })

  it('PRESERVES authored diameter when mode=spin (the "operator-authored" guard)', async () => {
    // State B: once the operator switches to spin mode, the auto-sync
    // STOPS. This is the direct analog of Page 1.2's cgAuthored=true
    // path — the hand-typed value must not be silently overwritten by
    // a later frame edit. The operator goes to Page 1.2, changes
    // diameter — the spin diameter STAYS.
    const w = mountPage()
    await flush(w)
    const vehicle = useVehicleStore()
    seedDraft(vehicle, {
      initialDiameterM: 0.13,
      initialSpinDiameterM: 0.127, // operator hand-typed a 5-inch shell
      stabilizationMode: 'spin',
    })
    await flush(w)
    expect(vehicle.draft.aerodynamics!.spinBodyDiameterM).toBe(0.127)
    // Operator navigates to Page 1.2 and edits the frame diameter.
    vehicle.update({
      frame: {
        length_m: 1.0,
        diameter_m: 0.250, // new value
        finenessRatio: 1.0 / 0.250,
        wallThicknessMm: 2.0,
      },
    })
    await flush(w)
    // The authored spin diameter must remain unchanged (the watcher
    // bailed at the mode check on line 106).
    expect(vehicle.draft.aerodynamics!.spinBodyDiameterM).toBe(0.127)
  })

  it('PRESERVES diameter on signed drafts even in mode=fin (Gap C closure backstop)', async () => {
    // State C: signed-draft guard added in J-R7.31.33 Gap C closure.
    // Even if the operator is in mode=fin (the heuristic-sync path),
    // a signed draft must NOT auto-sync diameter — the immutability
    // contract beats the auto-sync convenience.
    const w = mountPage()
    await flush(w)
    const vehicle = useVehicleStore()
    seedDraft(vehicle, {
      initialDiameterM: 0.13,
      initialSpinDiameterM: 0.13,
      stabilizationMode: 'fin',
    })
    await flush(w)
    const beforeDiameter = vehicle.draft.aerodynamics!.spinBodyDiameterM
    // Sign the draft.
    vehicle.signedAt = new Date().toISOString()
    await flush(w)
    // Now try to change the frame diameter directly on the proxy (the
    // store-layer guard would reject `vehicle.update(...)`; we want
    // to prove the WATCHER itself bails even when the diameter does
    // change on the proxy).
    if (vehicle.draft.frame) {
      vehicle.draft.frame.diameter_m = 0.250
    }
    await flush(w)
    // The Vue gate bailed — diameter unchanged.
    expect(vehicle.draft.aerodynamics!.spinBodyDiameterM).toBe(beforeDiameter)
  })

  it('Bail 1 — does nothing when aerodynamics is null', async () => {
    // The watcher reads `vehicle.draft.aerodynamics` and returns
    // early when null. The bootstrap watchEffect normally seeds
    // aerodynamics before the diameter watcher fires; this test
    // forces the null state via signed-draft + null aerodynamics
    // (signed bypasses the bootstrap, so aerodynamics stays null).
    const vehicle = useVehicleStore()
    vehicle.signedAt = new Date().toISOString() // sign first
    expect(vehicle.draft.aerodynamics).toBeNull()
    const w = mountPage()
    await flush(w)
    // The watcher's `if (!vehicle.draft.aerodynamics) return` fires.
    // The signed-draft path already covered above also keeps
    // aerodynamics null. Sanity: still null after a frame change.
    if (vehicle.draft.frame) {
      vehicle.draft.frame.diameter_m = 0.300
    }
    await flush(w)
    expect(vehicle.draft.aerodynamics).toBeNull()
  })

  it('Bail 2 — does nothing when newDiam is null/undefined', async () => {
    const w = mountPage()
    await flush(w)
    const vehicle = useVehicleStore()
    seedDraft(vehicle, {
      initialDiameterM: 0.13,
      initialSpinDiameterM: 0.13,
      stabilizationMode: 'fin',
    })
    await flush(w)
    const beforeDiameter = vehicle.draft.aerodynamics!.spinBodyDiameterM
    // Setting the frame to null is allowed by the store update path
    // (the type is `frame: FrameSpec | null`), and the watcher must
    // bail because `newDiam == null` is checked explicitly.
    vehicle.update({ frame: null as never })
    await flush(w)
    // No sync attempted.
    expect(vehicle.draft.aerodynamics!.spinBodyDiameterM).toBe(beforeDiameter)
  })
})

// ===========================================================================
// SECTION 3 — Store-layer defense-in-depth (J-R7.31.5 backstop)
// ===========================================================================
//
// Mirrors Page 1.2's `useVehicleStore.update()` rejection on signed
// drafts (the "store-layer guard rejects mass patches" test pattern
// from page16_a11y.spec.ts). This is the SECOND layer of defense:
// even if the Vue gate were silently removed in a future refactor,
// the store rejects any aerodynamics patch on a signed draft.
// ===========================================================================

describe('aerodynamics mutation guard — store-layer defense-in-depth', () => {
  it('vehicle.update() rejects aerodynamics patches on signed drafts', () => {
    const vehicle = useVehicleStore()
    vehicle.update({
      aerodynamics: {
        preset: 'tactical-tail',
        csvFilename: null,
        csvGrid: null,
        aeroTableOverrides: null,
        caMultiplier: 1.0,
        enableHighMachCorrections: false,
        highMachConeHalfAngleDeg: 12.0,
        stabilizationMode: 'fin',
        initialSpinRateRadS: 0.0,
        spinBodyDiameterM: 0.127,
        spinMagnusCoefficient: 0.30,
        spinRollingDampingCoefficient: -0.001,
      },
    })
    const beforeSpin = vehicle.draft.aerodynamics!.spinBodyDiameterM
    vehicle.signedAt = new Date().toISOString()
    // Attempt a mutation — store guard rejects.
    vehicle.update({
      aerodynamics: {
        ...vehicle.draft.aerodynamics!,
        spinBodyDiameterM: 9.99, // wildly different
      },
    })
    expect(vehicle.draft.aerodynamics!.spinBodyDiameterM).toBe(beforeSpin)
  })

  it('signed-draft guard rejects EVERY aerodynamics field (parametrised lockdown)', () => {
    // Lock the contract: NO aerodynamics field can be mutated on a
    // signed draft. Mirrors page16_a11y's parametrised "every input
    // is disabled" check, but at the store layer (a single
    // vehicle.update() call patches all fields atomically).
    const vehicle = useVehicleStore()
    vehicle.update({
      aerodynamics: {
        preset: 'tactical-tail',
        csvFilename: null,
        csvGrid: null,
        aeroTableOverrides: null,
        caMultiplier: 1.0,
        enableHighMachCorrections: false,
        highMachConeHalfAngleDeg: 12.0,
        stabilizationMode: 'fin',
        initialSpinRateRadS: 0.0,
        spinBodyDiameterM: 0.127,
        spinMagnusCoefficient: 0.30,
        spinRollingDampingCoefficient: -0.001,
      },
    })
    const baseline = { ...vehicle.draft.aerodynamics! }
    vehicle.signedAt = new Date().toISOString()
    // Attempt to mutate every field at once.
    vehicle.update({
      aerodynamics: {
        preset: 'custom-csv',
        csvFilename: 'attack.csv',
        csvGrid: { machAxis: [], alphaAxisDeg: [], ca: [], cn: [], cm: [] },
        aeroTableOverrides: null,
        caMultiplier: 9.99,
        enableHighMachCorrections: true,
        highMachConeHalfAngleDeg: 44.0,
        stabilizationMode: 'spin',
        initialSpinRateRadS: 1500.0,
        spinBodyDiameterM: 1.5,
        spinMagnusCoefficient: 0.85,
        spinRollingDampingCoefficient: -0.5,
      },
    })
    // All 11 fields stayed at the baseline values.
    expect(vehicle.draft.aerodynamics).toEqual(baseline)
  })
})
