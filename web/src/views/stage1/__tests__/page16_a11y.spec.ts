// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.34.MASS (2026-05-25) — Rule #22 + Rule #25 a11y regression guard
// for Page 1.6 (Mass properties). Mirrors Page 1.2's a11y pattern
// reference (`page12_a11y.spec.ts`).
//
// Pre-fix, the cgWarning + propellant warning banners had no
// `role="alert"` / `aria-live`, the 8 inputs had no `aria-label`,
// and signed drafts were not disabled at the DOM level (the store
// silently rejected the patch, but the operator had no visual cue).
//
// Post-fix, every input carries `:disabled="isSigned"` + an explicit
// `aria-label`, both warning banners carry `role="alert"` +
// `aria-live="polite"` + `aria-atomic="true"`, and `data-testid`
// attributes give this spec stable selectors.
//
// @req SR-DSN-A11Y-LIVE-FEEDBACK-001 Rule #22 + Rule #25 + Rule #31
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

import Page16Mass from '@/views/stage1/Page16Mass.vue'
import { useVehicleStore } from '@/stores/useVehicleStore'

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

function mountPage() {
  // Stub the wizard chrome so the test stays focused on Page16 itself
  // (mirrors `page12_a11y.spec.ts` setup).
  wrapper = mount(Page16Mass, {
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
      },
    },
  })
  return wrapper
}

const INPUT_TESTIDS = [
  'wet-mass-input',
  'wet-cg-input',
  'wet-inertia-xx-input',
  'wet-inertia-yy-input',
  'wet-inertia-zz-input',
  'dry-mass-input',
  'dry-cg-input',
  'dry-inertia-xx-input',
  'dry-inertia-yy-input',
  'dry-inertia-zz-input',
] as const

describe('Page 1.6 — a11y contract (J-R7.34.MASS)', () => {
  it('every mass / CG / inertia input has a descriptive aria-label', async () => {
    const w = mountPage()
    const vehicle = useVehicleStore()
    // J-R7.RULE94.BLANK: a blank draft renders the empty-state, not the
    // input grid. Seed mass so the inputs render before asserting a11y.
    vehicle.update({
      massProperties: {
        wet: { mass_kg: 15.0, cg_x_m: 0.55, inertia_kgm2: [0.05, 1.4, 1.4] },
        dry: { mass_kg: 11.0, cg_x_m: 0.5, inertia_kgm2: [0.04, 1.1, 1.1] },
      },
    })
    await w.vm.$nextTick()
    for (const tid of INPUT_TESTIDS) {
      const input = w.find(`[data-testid="${tid}"]`)
      expect(input.exists(), `input ${tid} should be present`).toBe(true)
      const label = input.attributes('aria-label')
      expect(label, `${tid} should carry an aria-label`).toBeTruthy()
      // Sanity: the label mentions the SI unit so screen readers
      // announce it after the value.
      expect(label).toMatch(/kilograms|metres|kilogram metres squared/i)
    }
  })

  it('propellant warning banner carries role="alert" + aria-live="polite"', async () => {
    const w = mountPage()
    const vehicle = useVehicleStore()
    // Force wet <= dry → propellantMass <= 0 → banner renders.
    vehicle.update({
      massProperties: {
        wet: { mass_kg: 5.0, cg_x_m: 0.5, inertia_kgm2: [0.01, 0.1, 0.1] },
        dry: { mass_kg: 8.0, cg_x_m: 0.45, inertia_kgm2: [0.01, 0.08, 0.08] },
      },
    })
    await w.vm.$nextTick()
    const banner = w.find('[data-testid="propellant-warning"]')
    expect(banner.exists(), 'propellant warning should render when wet <= dry').toBe(true)
    expect(banner.attributes('role')).toBe('alert')
    expect(banner.attributes('aria-live')).toBe('polite')
    expect(banner.attributes('aria-atomic')).toBe('true')
  })

  it('cg warning banner carries role="alert" + aria-live="polite"', async () => {
    const w = mountPage()
    const vehicle = useVehicleStore()
    // Frame length < CG → cgWarning renders.
    vehicle.update({
      frame: {
        length_m: 0.50,
        diameter_m: 0.10,
        finenessRatio: 5.0,
        wallThicknessMm: 2.0,
      },
      massProperties: {
        // CG > frame length triggers warning.
        wet: { mass_kg: 12.0, cg_x_m: 0.90, inertia_kgm2: [0.05, 1.4, 1.4] },
        dry: { mass_kg: 10.0, cg_x_m: 0.85, inertia_kgm2: [0.04, 1.1, 1.1] },
      },
    })
    await w.vm.$nextTick()
    const banner = w.find('[data-testid="cg-warning"]')
    expect(banner.exists(), 'cg warning should render when wet CG > body length').toBe(true)
    expect(banner.attributes('role')).toBe('alert')
    expect(banner.attributes('aria-live')).toBe('polite')
    expect(banner.attributes('aria-atomic')).toBe('true')
  })
})

describe('Page 1.6 — signed-draft guard (J-R7.34.MASS, Rule #31 Gap #4 link)', () => {
  it('all mass inputs are enabled on an unsigned draft', async () => {
    const w = mountPage()
    const vehicle = useVehicleStore()
    vehicle.update({
      massProperties: {
        wet: { mass_kg: 15.0, cg_x_m: 0.55, inertia_kgm2: [0.05, 1.4, 1.4] },
        dry: { mass_kg: 11.0, cg_x_m: 0.50, inertia_kgm2: [0.04, 1.1, 1.1] },
      },
    })
    // J-R7.RULE94.BLANK: let the empty-state → input-grid swap flush.
    await w.vm.$nextTick()
    expect(vehicle.signedAt).toBeNull()
    for (const tid of INPUT_TESTIDS) {
      const input = w.find(`[data-testid="${tid}"]`)
      expect(
        input.attributes('disabled'),
        `${tid} should NOT be disabled on unsigned draft`,
      ).toBeUndefined()
    }
  })

  it('signed draft disables all mass inputs (Rule #31 Gap #4 link)', async () => {
    const w = mountPage()
    const vehicle = useVehicleStore()
    vehicle.update({
      massProperties: {
        wet: { mass_kg: 15.0, cg_x_m: 0.55, inertia_kgm2: [0.05, 1.4, 1.4] },
        dry: { mass_kg: 11.0, cg_x_m: 0.50, inertia_kgm2: [0.04, 1.1, 1.1] },
      },
    })
    // Simulate signing — direct ref mutation because `update()` blocks
    // writes to a signed draft (that is exactly the contract we test).
    // `signedAt` is a top-level store ref, not a draft property.
    vehicle.signedAt = new Date().toISOString()
    await w.vm.$nextTick()
    for (const tid of INPUT_TESTIDS) {
      const input = w.find(`[data-testid="${tid}"]`)
      expect(
        input.attributes('disabled'),
        `${tid} MUST be disabled on signed draft`,
      ).toBeDefined()
    }
  })

  it('signed-draft guard: store.update() silently rejects mass patches (Rule #11 + Rule #31)', () => {
    const vehicle = useVehicleStore()
    vehicle.update({
      massProperties: {
        wet: { mass_kg: 12.0, cg_x_m: 0.55, inertia_kgm2: [0.05, 1.4, 1.4] },
        dry: { mass_kg: 10.0, cg_x_m: 0.50, inertia_kgm2: [0.04, 1.1, 1.1] },
      },
    })
    // Capture a deep snapshot so the assertion compares values, not
    // references — `update()` does `Object.assign(draft.value, patch)`
    // which mutates in-place; a rejected patch leaves the existing
    // reference unchanged regardless.
    const beforeWet = { ...vehicle.draft.massProperties!.wet }
    const beforeDry = { ...vehicle.draft.massProperties!.dry }
    vehicle.signedAt = new Date().toISOString()
    vehicle.update({
      massProperties: {
        wet: { mass_kg: 999.0, cg_x_m: 9.99, inertia_kgm2: [9.9, 99.9, 99.9] },
        dry: { mass_kg: 999.0, cg_x_m: 9.99, inertia_kgm2: [9.9, 99.9, 99.9] },
      },
    })
    // Patch must be rejected — massProperties unchanged after signing.
    expect(vehicle.draft.massProperties!.wet).toEqual(beforeWet)
    expect(vehicle.draft.massProperties!.dry).toEqual(beforeDry)
  })
})

// ===========================================================================
// J-R7.34.MASS-GUARDB — Rule #31 Gap B closure (defense-in-depth on the
// watchEffect bootstrap path).
// ===========================================================================
//
// Pre-fix the watchEffect at Page16Mass.vue:125 read
// `vehicle.draft.massProperties === null` and called
// `vehicle.update({ massProperties: defaultStageMass(0) })` unconditionally
// — the store-layer `update()` guard at useVehicleStore.ts:268-281 caught
// the signed-draft case silently in production (DEV got a console.warn,
// PROD got nothing). If the store guard ever weakens (refactor accident,
// race condition between Object.assign and signedAt mutation), the
// watchEffect would silently overwrite a signed draft's null massProperties
// with heuristic defaults — Rule #11 invariant violation (signed drafts
// are immutable by contract).
//
// Post-fix the watchEffect explicitly bails on `isSigned.value` BEFORE
// touching the store. Two layers of defense:
//   1. The Vue-side explicit gate (intent-at-source, Rule #15)
//   2. The Pinia-side update() guard (defense-in-depth, Rule #13)
//
// The tests below lock both layers + the page-level invariant that a
// signed draft with massProperties=null at mount time STAYS null after
// the bootstrap watchEffect would normally fire.
// ===========================================================================

describe('Page 1.6 — watchEffect bootstrap signed-draft escape (Gap B closure)', () => {
  it('signs the draft FIRST → mount → massProperties stays null (watchEffect bailed)', async () => {
    // Critical ordering: sign the draft BEFORE mounting Page16Mass.vue.
    // The store guard alone (pre-Gap-B-fix) would still catch this
    // because update() rejects on signed drafts — but we want a test
    // that locks the Vue-side intent-at-source check too. After mount
    // + flush, massProperties MUST still be null (the bootstrap path
    // was blocked at the watchEffect itself, not just at the store).
    const vehicle = useVehicleStore()
    // Pre-condition: draft is signed AND massProperties is null.
    expect(vehicle.draft.massProperties).toBeNull()
    vehicle.signedAt = new Date().toISOString()
    expect(vehicle.signedAt).not.toBeNull()
    // Now mount Page16Mass — the watchEffect would fire during setup()
    // and attempt to bootstrap, but the new `isSigned.value` gate
    // (Rule #15 intent-at-source) bails before reaching `update()`.
    const w = mountPage()
    await w.vm.$nextTick()
    await w.vm.$nextTick()
    // The bootstrap must NOT have escaped. massProperties stays null
    // because the watchEffect bailed at the isSigned check.
    expect(vehicle.draft.massProperties).toBeNull()
  })

  it('unsigned draft → mount → NO auto-seed; explicit init button seeds legacy anchors', async () => {
    // J-R7.RULE94.BLANK Phase C (2026-06-07): the silent mount-time
    // bootstrap was removed (operator request «لا اريد ان تظهر اي
    // بيانات افتراضية نهائيا»). A blank unsigned draft now STAYS null
    // after mount and renders the empty-state; the operator must click
    // the explicit init button, which writes the same legacy 12.5 /
    // 11.1 anchors (operator-acknowledged, not silent).
    const vehicle = useVehicleStore()
    expect(vehicle.draft.massProperties).toBeNull()
    expect(vehicle.signedAt).toBeNull()
    const w = mountPage()
    await w.vm.$nextTick()
    await w.vm.$nextTick()
    // No auto-seed: massProperties is still null, empty-state visible.
    expect(vehicle.draft.massProperties).toBeNull()
    expect(w.find('[data-testid="mass-empty-state"]').exists()).toBe(true)
    // Explicit operator action → legacy defaults applied.
    await w.find('[data-testid="mass-init-button"]').trigger('click')
    await w.vm.$nextTick()
    expect(vehicle.draft.massProperties).not.toBeNull()
    expect(vehicle.draft.massProperties!.wet.mass_kg).toBe(12.5)
    expect(vehicle.draft.massProperties!.dry.mass_kg).toBe(11.1)
  })

  it('defense-in-depth: even if the Vue gate were removed, store update() still rejects', async () => {
    // This test exercises the SECOND layer of defense (Rule #13
    // backstop). If a future refactor accidentally removes the
    // `if (isSigned.value) return` line in Page16Mass.vue, the
    // store-layer guard MUST still prevent the write. This locks
    // the contract from the store side — calling update() directly
    // (the same call the watchEffect would make) on a signed draft.
    const vehicle = useVehicleStore()
    expect(vehicle.draft.massProperties).toBeNull()
    vehicle.signedAt = new Date().toISOString()
    // Direct call mirroring what the watchEffect would do.
    vehicle.update({
      massProperties: {
        wet: { mass_kg: 12.5, cg_x_m: 0.55, inertia_kgm2: [0.05, 1.4, 1.4] },
        dry: { mass_kg: 11.1, cg_x_m: 0.50, inertia_kgm2: [0.04, 1.1, 1.1] },
      },
    })
    // Store guard rejected — massProperties unchanged.
    expect(vehicle.draft.massProperties).toBeNull()
  })

  it('patchAnchor edits also respect the signed-draft guard (input @input contract)', async () => {
    // The watchEffect is one write path. The other is the
    // `patchAnchor` function bound to every input's @input handler.
    // It calls `vehicle.update({ massProperties: next, cgAuthored })`
    // which goes through the same store-layer guard. The inputs are
    // also DOM-disabled (covered by the "all mass inputs are
    // enabled/disabled" tests above), but a programmatic dispatch
    // (synthetic event, accessibility tool) could still trigger
    // @input. This test locks that path.
    const w = mountPage()
    const vehicle = useVehicleStore()
    vehicle.update({
      massProperties: {
        wet: { mass_kg: 12.5, cg_x_m: 0.55, inertia_kgm2: [0.05, 1.4, 1.4] },
        dry: { mass_kg: 11.1, cg_x_m: 0.50, inertia_kgm2: [0.04, 1.1, 1.1] },
      },
    })
    // Capture state then sign.
    const beforeWetMass = vehicle.draft.massProperties!.wet.mass_kg
    vehicle.signedAt = new Date().toISOString()
    await w.vm.$nextTick()
    // Programmatically dispatch an @input event on the wet-mass input
    // (the @input handler is the patchAnchor call site). Even though
    // the input is :disabled=isSigned, jsdom permits synthetic dispatch
    // so we test the underlying handler too.
    const wetMassInput = w.find('[data-testid="wet-mass-input"]')
    const inputEl = wetMassInput.element as HTMLInputElement
    inputEl.value = '777.0'
    await wetMassInput.trigger('input')
    await w.vm.$nextTick()
    // Store guard rejected — wet mass unchanged.
    expect(vehicle.draft.massProperties!.wet.mass_kg).toBe(beforeWetMass)
  })
})
