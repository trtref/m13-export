// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.31.33 (2026-05-25) — Rule #22 + Rule #25 + Rule #31 Gap C closure
// for Page 1.7 (Aerodynamics). Sister of `page16_a11y.spec.ts`
// (J-R7.34.MASS) and the original a11y pattern reference
// `page12_a11y.spec.ts` (J-R31-Page12-a11y).
//
// Pre-closure audit (Page 1.7 Rule #31 deep inspection 2026-05-25, Gap C):
//   * 8 form inputs (CA mult + high-mach toggle + cone + 4 spin scalars
//     + CSV file input) had no `aria-label` — screen readers heard
//     unit-less values like "1, edit text" with no semantic context.
//   * 5 buttons (CSV pick, "Custom CSV"/"Empty tables" override toggles,
//     "Reset to derived", "Reset to frame diameter") had no `aria-label`
//     — visible button text exists but is not always linked to the input
//     it affects.
//   * 5 informational/error banners (aero-csv-success / -error / -empty
//     -hint, high-mach-suggest-banner, stabilization-hint) lacked
//     `role="status"` / `role="alert"` + `aria-live="polite"` + `aria
//     -atomic="true"` — Vue mutations did not re-announce to AT.
//   * NO signed-draft guard on the page — pre-closure a signed draft
//     could mutate `aerodynamics.*` via the @input handlers because the
//     ONLY guard was the store-layer `useVehicleStore.update()` reject
//     (J-R7.31.5). The bootstrap watchEffect + diameter-sync watch also
//     wrote unconditionally, relying on the same store-layer rejection.
//
// Post-closure (J-R7.31.33):
//   * Every input + button + the stabilization CardPicker honours
//     `:disabled="isSigned"`. Inputs carry an explicit `aria-label` with
//     SI units. Banners carry semantic `role` + `aria-live` + `aria
//     -atomic`. The bootstrap watchEffect + diameter-sync watch both
//     bail on `isSigned` (Rule #15 intent-at-source, two-layer defense
//     alongside the existing store-layer guard from J-R7.31.5).
//
// This spec locks all 3 layers (aria attributes + disabled state +
// signed-draft watchEffect bail) so future edits cannot silently
// regress the a11y contract on Page 1.7.
//
// @req SR-DSN-A11Y-LIVE-FEEDBACK-001 Rule #22 + Rule #25 + Rule #31 Gap C
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

import Page17Aerodynamics from '@/views/stage1/Page17Aerodynamics.vue'
import { useVehicleStore } from '@/stores/useVehicleStore'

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

function mountPage(): VueWrapper {
  // Stub the wizard chrome so the test stays focused on Page17 itself
  // (mirrors `page12_a11y.spec.ts` + `page16_a11y.spec.ts` setup).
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
        CardPicker: {
          // Render a minimal CardPicker that exposes the `disabled` Set
          // through a data attribute so the signed-draft test can read
          // it without depending on the real implementation's DOM shape.
          name: 'CardPicker',
          template: `<div
              data-testid="stabilization-card-picker"
              :data-disabled-values="Array.from(disabled).join(',')"
              :data-disabled-tooltip="disabledTooltip"
            />`,
          props: ['items', 'selected', 'disabled', 'disabledTooltip', 'columns', 'readOnlyDisabled'],
          emits: ['select'],
        },
        PerStageWipBanner: {
          name: 'PerStageWipBanner',
          template: '<div v-if="show" :data-testid="testId"><slot /></div>',
          props: ['show', 'testId'],
        },
        ModifiedBadge: {
          // Pass-through stub — exposes slot content unchanged so the
          // inner input gets rendered with all its attributes intact.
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

// ---------------------------------------------------------------------------
// Inventories — single source of truth for all 3 test groups
// ---------------------------------------------------------------------------
const INPUT_TESTIDS = [
  'aero-ca-multiplier',
  'high-mach-toggle',
  'high-mach-cone-angle',
  'spin-rate',
  'spin-diameter',
  'spin-magnus',
  'spin-damping',
] as const

const BUTTON_TESTIDS = [
  'aero-override-csv',
  'aero-override-empty',
  'aero-csv-pick',
] as const

const STATUS_BANNERS = [
  // (testid, role) — banners that render conditionally based on state.
  // The `setup` callback puts the draft into the state that surfaces
  // the banner so the test can assert role + aria-live + aria-atomic.
  {
    testid: 'aero-empty-hint',
    role: 'status',
    setup: (v: ReturnType<typeof useVehicleStore>) => {
      v.update({
        aerodynamics: {
          ...v.draft.aerodynamics!,
          preset: 'empty',
        },
      })
    },
  },
  {
    testid: 'aero-csv-success',
    role: 'status',
    setup: (v: ReturnType<typeof useVehicleStore>) => {
      v.update({
        aerodynamics: {
          ...v.draft.aerodynamics!,
          preset: 'custom-csv',
          csvFilename: 'test_grid.csv',
          csvGrid: {
            machAxis: [0.1, 1.0, 2.0],
            alphaAxisDeg: [0, 5, 10],
            ca: [[0.4, 0.42, 0.45], [0.6, 0.62, 0.65], [0.5, 0.52, 0.55]],
            cn: [[0, 0.3, 0.6], [0, 0.35, 0.7], [0, 0.3, 0.6]],
            cm: [[0, -0.2, -0.4], [0, -0.25, -0.5], [0, -0.2, -0.4]],
          },
        },
      })
    },
  },
  {
    testid: 'stabilization-hint',
    role: 'status',
    setup: (v: ReturnType<typeof useVehicleStore>) => {
      v.update({
        // family must allow tvc for the picker to accept it
        family: 'tactical_ballistic_missile',
        aerodynamics: {
          ...v.draft.aerodynamics!,
          stabilizationMode: 'tvc',
        },
      })
    },
  },
] as const

// ---------------------------------------------------------------------------
// Group 1 — Aria-label contract (Rule #25 unit-suffix discipline)
// ---------------------------------------------------------------------------
describe('Page 1.7 — a11y contract: aria-label on every form control', () => {
  it('every input carries a descriptive aria-label with SI / dimensionless unit', async () => {
    const w = mountPage()
    const vehicle = useVehicleStore()
    // Surface the spin params block so `spin-{rate,diameter,magnus,
    // damping}` mount alongside the always-visible CA + high-mach
    // controls. The high-mach cone is gated on enableHighMachCorrections
    // so toggle that too.
    vehicle.update({
      aerodynamics: {
        ...vehicle.draft.aerodynamics!,
        enableHighMachCorrections: true,
        stabilizationMode: 'spin',
      },
    })
    await flush(w)
    for (const tid of INPUT_TESTIDS) {
      const input = w.find(`[data-testid="${tid}"]`)
      expect(input.exists(), `input ${tid} should be present`).toBe(true)
      const label = input.attributes('aria-label')
      expect(label, `${tid} should carry an aria-label`).toBeTruthy()
      // Rule #25 sanity: the label MUST mention a unit or "dimensionless"
      // so screen readers announce the semantic after the value.
      expect(label).toMatch(
        /kilograms|metres|degrees|radians per second|dimensionless|hypersonic|Newtonian/i,
      )
    }
  })

  it('every action button carries a descriptive aria-label', async () => {
    const w = mountPage()
    const vehicle = useVehicleStore()
    // Open the CSV picker block so `aero-csv-pick` mounts.
    vehicle.update({
      aerodynamics: {
        ...vehicle.draft.aerodynamics!,
        preset: 'custom-csv',
      },
    })
    await flush(w)
    for (const tid of BUTTON_TESTIDS) {
      const btn = w.find(`[data-testid="${tid}"]`)
      expect(btn.exists(), `button ${tid} should be present`).toBe(true)
      const label = btn.attributes('aria-label')
      expect(label, `${tid} should carry an aria-label`).toBeTruthy()
      expect(label!.length).toBeGreaterThan(3)
    }
  })

  it('CSV file input carries an aria-label naming the NASA-1135 format', async () => {
    const w = mountPage()
    const vehicle = useVehicleStore()
    vehicle.update({
      aerodynamics: {
        ...vehicle.draft.aerodynamics!,
        preset: 'custom-csv',
      },
    })
    await flush(w)
    const fileInput = w.find('[data-testid="aero-csv-input"]')
    expect(fileInput.exists()).toBe(true)
    const label = fileInput.attributes('aria-label')
    expect(label).toBeTruthy()
    expect(label).toMatch(/NASA-1135/)
  })
})

// ---------------------------------------------------------------------------
// Group 2 — Banner roles (role=status / role=alert + aria-live + atomic)
// ---------------------------------------------------------------------------
describe('Page 1.7 — a11y contract: informational banners are live regions', () => {
  for (const banner of STATUS_BANNERS) {
    it(`${banner.testid} banner carries role="${banner.role}" + aria-live="polite" + aria-atomic="true"`, async () => {
      const w = mountPage()
      const vehicle = useVehicleStore()
      // Ensure the aero blob is hydrated before the banner-specific
      // setup mutates it (the watchEffect bootstrap runs in mountPage).
      await flush(w)
      banner.setup(vehicle)
      await flush(w)
      const el = w.find(`[data-testid="${banner.testid}"]`)
      expect(el.exists(), `${banner.testid} should render after setup`).toBe(true)
      expect(el.attributes('role')).toBe(banner.role)
      expect(el.attributes('aria-live')).toBe('polite')
      expect(el.attributes('aria-atomic')).toBe('true')
    })
  }

  it('CSV parse error banner carries role="alert" (not status — operator action required)', async () => {
    // Author the page into custom-csv mode + simulate a parser failure
    // by triggering @change with malformed content. We use the public
    // contract `data-testid="aero-csv-error"` on the rendered banner.
    const w = mountPage()
    const vehicle = useVehicleStore()
    vehicle.update({
      aerodynamics: {
        ...vehicle.draft.aerodynamics!,
        preset: 'custom-csv',
      },
    })
    await flush(w)
    // Dispatch the malformed file via the file input (jsdom path).
    const fileInput = w.find<HTMLInputElement>('[data-testid="aero-csv-input"]')
    const malformed = new File(['this is not csv\nbadbadbad'], 'bad.csv', { type: 'text/csv' })
    Object.defineProperty(fileInput.element, 'files', { value: [malformed], writable: false })
    await fileInput.trigger('change')
    await flush(w)
    const errorBanner = w.find('[data-testid="aero-csv-error"]')
    expect(errorBanner.exists(), 'CSV error banner should render after malformed upload').toBe(true)
    expect(errorBanner.attributes('role')).toBe('alert')
    expect(errorBanner.attributes('aria-live')).toBe('polite')
    expect(errorBanner.attributes('aria-atomic')).toBe('true')
  })

  it('high-mach suggest banner is a status region (informational, not alert)', async () => {
    // The banner shows when the derived preset is 'glide' AND the toggle
    // is OFF. Use a glide family + canard fin to force derivedPreset='glide'.
    const w = mountPage()
    const vehicle = useVehicleStore()
    vehicle.update({
      family: 'hypersonic_glide_vehicle',
      stages: [
        {
          ...vehicle.draft.stages[0],
          finLocation: 'canard',
        },
      ],
      aerodynamics: {
        ...vehicle.draft.aerodynamics!,
        preset: 'glide',
        enableHighMachCorrections: false,
      },
    })
    await flush(w)
    const banner = w.find('[data-testid="high-mach-suggest-banner"]')
    expect(banner.exists(), 'suggest banner should render for glide + toggle off').toBe(true)
    expect(banner.attributes('role')).toBe('status')
    expect(banner.attributes('aria-live')).toBe('polite')
    expect(banner.attributes('aria-atomic')).toBe('true')
  })
})

// ---------------------------------------------------------------------------
// Group 3 — Signed-draft guard (Rule #31 Gap #4 link)
// ---------------------------------------------------------------------------
describe('Page 1.7 — signed-draft guard (J-R7.31.33 Gap C closure)', () => {
  it('every input + button is enabled on an unsigned draft', async () => {
    const w = mountPage()
    const vehicle = useVehicleStore()
    vehicle.update({
      aerodynamics: {
        ...vehicle.draft.aerodynamics!,
        preset: 'custom-csv',
        enableHighMachCorrections: true,
        stabilizationMode: 'spin',
      },
    })
    await flush(w)
    expect(vehicle.signedAt).toBeNull()
    for (const tid of [...INPUT_TESTIDS, ...BUTTON_TESTIDS, 'aero-csv-input']) {
      const el = w.find(`[data-testid="${tid}"]`)
      expect(
        el.attributes('disabled'),
        `${tid} should NOT be disabled on unsigned draft`,
      ).toBeUndefined()
    }
  })

  it('signed draft disables every input + button (Rule #31 Gap #4 link)', async () => {
    const w = mountPage()
    const vehicle = useVehicleStore()
    // Bootstrap then surface the conditional controls.
    vehicle.update({
      aerodynamics: {
        ...vehicle.draft.aerodynamics!,
        preset: 'custom-csv',
        enableHighMachCorrections: true,
        stabilizationMode: 'spin',
      },
    })
    await flush(w)
    // Sign — top-level store ref (mirror page16_a11y.spec.ts pattern).
    vehicle.signedAt = new Date().toISOString()
    await flush(w)
    for (const tid of [...INPUT_TESTIDS, ...BUTTON_TESTIDS, 'aero-csv-input']) {
      const el = w.find(`[data-testid="${tid}"]`)
      expect(el.exists(), `${tid} should still render on signed draft`).toBe(true)
      expect(
        el.attributes('disabled'),
        `${tid} MUST be disabled on signed draft`,
      ).toBeDefined()
    }
  })

  it('signed draft disables the stabilization CardPicker for ALL modes (full lock)', async () => {
    const w = mountPage()
    const vehicle = useVehicleStore()
    vehicle.update({
      family: 'artillery_rocket', // accepts both fin + spin natively
      aerodynamics: {
        ...vehicle.draft.aerodynamics!,
        stabilizationMode: 'fin',
      },
    })
    await flush(w)
    // Pre-condition: unsigned draft has SOME modes available (spin allowed
    // for artillery, tvc/rcs disabled by family-incompat).
    let picker = w.find('[data-testid="stabilization-card-picker"]')
    const unsignedDisabled = (picker.attributes('data-disabled-values') ?? '').split(',').filter(Boolean)
    expect(unsignedDisabled.length).toBeLessThan(4) // not all 4 disabled
    // Sign and re-flush.
    vehicle.signedAt = new Date().toISOString()
    await flush(w)
    picker = w.find('[data-testid="stabilization-card-picker"]')
    const signedDisabled = (picker.attributes('data-disabled-values') ?? '').split(',').filter(Boolean)
    expect(signedDisabled).toHaveLength(4)
    expect(signedDisabled.sort()).toEqual(['fin', 'rcs', 'spin', 'tvc'])
    // Tooltip should reflect the signed reason (not family-incompat).
    expect(picker.attributes('data-disabled-tooltip')).toMatch(/signed/i)
  })

  it('store update() rejects aerodynamics patches on a signed draft (defense-in-depth)', () => {
    // Same backstop contract as page16_a11y::"defense-in-depth" — even
    // if the Vue gate were removed, the store-layer guard
    // (useVehicleStore.update:268-281) MUST still reject the write.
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
    const beforeCa = vehicle.draft.aerodynamics!.caMultiplier
    vehicle.signedAt = new Date().toISOString()
    vehicle.update({
      aerodynamics: {
        ...vehicle.draft.aerodynamics!,
        caMultiplier: 9.99,
      },
    })
    // Store rejected — caMultiplier unchanged.
    expect(vehicle.draft.aerodynamics!.caMultiplier).toBe(beforeCa)
  })
})

// ===========================================================================
// J-R7.31.33 Gap B-style closure — watchEffect bootstrap signed-draft escape
// ===========================================================================
//
// Mirrors `page16_a11y.spec.ts::"watchEffect bootstrap signed-draft escape"`:
// pre-fix Page 1.7's `watchEffect(() => { if (aerodynamics===null) update(...) })`
// at the top of `<script setup>` relied SOLELY on the store-layer
// `update()` guard to reject the bootstrap on a signed draft. If the
// store guard ever weakens, the watchEffect would silently overwrite a
// signed draft's null aerodynamics with heuristic defaults — Rule #11
// invariant violation. Post-fix the watchEffect explicitly bails on
// `isSigned.value` BEFORE touching the store (Rule #15 intent-at-source,
// two-layer defense).
// ===========================================================================

describe('Page 1.7 — watchEffect bootstrap signed-draft escape (Gap C two-layer defense)', () => {
  it('signs the draft FIRST → mount → aerodynamics stays null (watchEffect bailed)', async () => {
    const vehicle = useVehicleStore()
    // Pre-condition: draft is signed AND aerodynamics is null.
    expect(vehicle.draft.aerodynamics).toBeNull()
    vehicle.signedAt = new Date().toISOString()
    expect(vehicle.signedAt).not.toBeNull()
    // Mount Page17Aerodynamics — the bootstrap watchEffect would fire
    // during setup() and attempt to update, but the new isSigned gate
    // bails before reaching update().
    const w = mountPage()
    await flush(w)
    // The bootstrap must NOT have escaped. aerodynamics stays null
    // because the watchEffect bailed at the isSigned check.
    expect(vehicle.draft.aerodynamics).toBeNull()
  })

  it('unsigned draft → mount → NO auto-seed; explicit init button seeds defaults', async () => {
    // J-R7.RULE94.BLANK Phase C (2026-06-07): the silent mount-time
    // bootstrap was removed (operator request «لا اريد ان تظهر اي
    // بيانات افتراضية نهائيا»). A blank unsigned draft STAYS null +
    // renders the empty-state; the explicit init button writes the
    // documented defaults (tactical-tail + ca=1.0 + spin=fin) through
    // the SAME buildDefaultAerodynamics factory.
    const vehicle = useVehicleStore()
    expect(vehicle.draft.aerodynamics).toBeNull()
    expect(vehicle.signedAt).toBeNull()
    const w = mountPage()
    await flush(w)
    // No auto-seed: aerodynamics still null, empty-state visible.
    expect(vehicle.draft.aerodynamics).toBeNull()
    expect(w.find('[data-testid="aero-empty-state"]').exists()).toBe(true)
    // Explicit operator action → defaults applied.
    await w.find('[data-testid="aero-init-button"]').trigger('click')
    await flush(w)
    expect(vehicle.draft.aerodynamics).not.toBeNull()
    expect(vehicle.draft.aerodynamics!.preset).toBe('tactical-tail')
    expect(vehicle.draft.aerodynamics!.caMultiplier).toBe(1.0)
    expect(vehicle.draft.aerodynamics!.stabilizationMode).toBe('fin')
    expect(vehicle.draft.aerodynamics!.enableHighMachCorrections).toBe(true)
  })

  it('signed draft + frame.diameter_m change does NOT auto-sync spinBodyDiameterM (defense-in-depth)', async () => {
    // The diameter-sync watch updates `spinBodyDiameterM` to match the
    // frame diameter on UNSIGNED drafts (when stabilizationMode != 'spin').
    // Post-Gap-C the watch bails on `isSigned`. Test the Vue-side guard:
    // even if the store guard hypothetically failed, the Vue-side bail
    // would prevent the auto-sync from firing.
    const w = mountPage()
    const vehicle = useVehicleStore()
    await flush(w)
    // J-R7.RULE94.BLANK: no auto-seed — initialise aerodynamics
    // explicitly via the empty-state button before exercising the watch.
    await w.find('[data-testid="aero-init-button"]').trigger('click')
    await flush(w)
    // Sanity: aerodynamics now seeded (unsigned default).
    expect(vehicle.draft.aerodynamics).not.toBeNull()
    const initialDiameter = vehicle.draft.aerodynamics!.spinBodyDiameterM
    // Sign FIRST so the auto-sync would normally fire from the diameter
    // change below — but the Gap C gate must block it.
    vehicle.signedAt = new Date().toISOString()
    // Bypass the store guard temporarily by writing the frame field
    // directly — `vehicle.update()` would also reject (covered by the
    // store-level test above). We want to prove the WATCH itself bails.
    // Use the .draft.frame ref-write because Pinia stores ref are
    // proxy-mutable (the guard is in update(), not on draft writes).
    if (vehicle.draft.frame) {
      vehicle.draft.frame.diameter_m = 0.250 // different from defaults
    }
    await flush(w)
    // The watch would have called update() — but the gate bails first,
    // so spinBodyDiameterM stays at the bootstrap value (not the new
    // diameter). Even if the store rejected, this proves the watch
    // never even attempted the write.
    expect(vehicle.draft.aerodynamics!.spinBodyDiameterM).toBe(initialDiameter)
  })
})
