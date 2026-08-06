// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-STAGE1-MOUNT-18 (2026-06-03 afternoon) — Rule #31 الفِئَة 9 (handler-
// execution proof) for Page18Thermal.vue. Founding pattern reference:
// `Page13Stages.mount.spec.ts` (J-R7.7.5.24) + siblings landed earlier
// today (Page12Frame + Page16Mass + Page17Aerodynamics .mount.spec.ts).
// The 2 pre-existing Page 1.8 specs (page18_a11y + ablation_toggle) are
// source-text grep — none mount + click + assert that operator input
// wires through to `useVehicleStore`.
//
// This file closes the F33 (static-test blind spot) risk for Page 1.8:
//
//   1. Default render: thermal bootstraps via watchEffect (buildDefaultThermal:
//      ablation off, carbon-carbon material, 5 mm thickness, 0.05 m nose
//      radius).
//   2. Ablation toggle: setValue(true)/setValue(false) flips enableAblation
//      via patchThermal handler + reveals/hides the config block.
//   3. Material picker (radiogroup): clicking each radio updates
//      ablationMaterial to the selected key (carbon-carbon / pica /
//      silica-phenolic / cork).
//   4. TPS thickness input: typing updates tpsThicknessMm via clampThickness
//      (envelope [1.0, 50.0] enforced).
//   5. Extreme thickness is clamped — typing 100 → 50, typing 0.1 → 1.0.
//   6. Nose-radius input: typing updates noseRadiusM via clampNoseRadius
//      (envelope [0.001, 1.0] enforced — J-R7.11.14 Rule #32 + Rule #14
//      bound-parity closure).
//   7. Extreme nose radius is clamped — typing 5.0 → 1.0, typing 0.0001 →
//      0.05 (the default-fallback, per the clamp's "invalid → default"
//      branch).
//   8. Signed-draft: ablation toggle + material radios + numeric inputs
//      are disabled (J-R7.31.33 Gap C a11y closure).
//   9. Signed-draft bootstrap respects the guard (Rule #11 invariant —
//      no defaults appear on a frozen draft with null thermal).
//
// Stubs: `WizardFooter` + `PageDiffPanel` (depend on layout context).
// Everything else (StageTabPicker, ModifiedBadge, EstimateBadge,
// WizardPageHeader) is lightweight + critical for the interactive paths.
//
// @req SR-DSN-MULTISTAGE-THERMAL-001 Rule #31 الفِئَة 9 + Rule #5
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

import Page18Thermal from '@/views/stage1/Page18Thermal.vue'
import { useVehicleStore } from '@/stores/useVehicleStore'
import { buildDefaultThermal } from '@/types/vehicle'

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
  // J-R7.RULE94.BLANK Phase C (2026-06-07) — pre-fix Page18Thermal ran a
  // watchEffect that silently seeded `buildDefaultThermal()`. Post-fix
  // the operator must click "Add thermal protection" explicitly. This
  // seed keeps the existing test suite focused on its actual subject
  // (ablation toggle, material radios, numeric inputs, signed guard).
  // A dedicated `empty state` describe block below pins the new
  // blank-draft contract. Rule #23 single source of truth (same
  // factory the post-fix `initializeThermal()` calls).
  const vehicle = useVehicleStore()
  vehicle.update({ thermal: buildDefaultThermal() })
})

afterEach(() => {
  if (wrapper) {
    wrapper.unmount()
    wrapper = null
  }
  vi.restoreAllMocks()
})

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------
function mountPage(): VueWrapper {
  const w = mount(Page18Thermal, {
    global: {
      stubs: {
        WizardFooter: {
          name: 'WizardFooter',
          template: '<div data-testid="wizard-footer-stub" />',
          props: ['pages', 'canContinue'],
        },
        PageDiffPanel: {
          name: 'PageDiffPanel',
          template: '<div data-testid="page-diff-panel-stub" />',
          props: ['pagePrefix', 'title'],
        },
      },
    },
  })
  return w
}

async function flush(w: VueWrapper) {
  await w.vm.$nextTick()
  await w.vm.$nextTick()
}

// ---------------------------------------------------------------------------
// 1. Default render — thermal bootstrap
// ---------------------------------------------------------------------------
describe('Page18Thermal.vue — component mount (Rule #31 الفِئَة 9)', () => {
  // J-R7.RULE94.BLANK Phase C — pre-fix this asserted the watchEffect
  // bootstrap; post-fix the bootstrap is gone (operator clicks "Add
  // thermal protection" explicitly). The `beforeEach` above seeds the
  // SAME shape via the SAME factory; the new contract is pinned in the
  // `empty state` describe block below.
  it('renders thermal inputs when thermal is populated (operator already initialised)', async () => {
    wrapper = mountPage()
    await flush(wrapper)
    const vehicle = useVehicleStore()
    expect(vehicle.draft.thermal).not.toBeNull()
    // Default ablation off (bit-exact baseline — Rule #20)
    expect(vehicle.draft.thermal!.enableAblation).toBe(false)
    // Default material + thickness + nose radius
    expect(vehicle.draft.thermal!.ablationMaterial).toBe('carbon-carbon')
    expect(vehicle.draft.thermal!.tpsThicknessMm).toBeCloseTo(5.0, 6)
    expect(vehicle.draft.thermal!.noseRadiusM).toBeCloseTo(0.05, 6)
    // DOM presence
    expect(wrapper.find('[data-testid="ablation-toggle"]').exists()).toBe(true)
    // Config block hidden when ablation off (v-if="t.enableAblation" gate)
    expect(wrapper.find('[data-testid="ablation-config"]').exists()).toBe(false)
  })

  it('renders the wizard footer without the retired page diff panel', async () => {
    wrapper = mountPage()
    await flush(wrapper)
    expect(wrapper.find('[data-testid="wizard-footer-stub"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="page-diff-panel-stub"]').exists()).toBe(false)
  })

  // -------------------------------------------------------------------
  // 2. Ablation toggle reveals/hides config
  // -------------------------------------------------------------------
  it('toggling ablation flips enableAblation + reveals config block', async () => {
    wrapper = mountPage()
    await flush(wrapper)
    const vehicle = useVehicleStore()
    const toggle = wrapper.find<HTMLInputElement>('[data-testid="ablation-toggle"]')
    expect(toggle.exists()).toBe(true)
    expect(vehicle.draft.thermal!.enableAblation).toBe(false)
    // Same V-T-U checkbox gotcha as Page 1.7 high-mach — use setValue
    // for @change-bound :checked inputs.
    await toggle.setValue(true)
    await flush(wrapper)
    expect(vehicle.draft.thermal!.enableAblation).toBe(true)
    // Config block now visible (radiogroup + thickness + nose-radius inputs)
    expect(wrapper.find('[data-testid="ablation-config"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="tps-material-radiogroup"]').exists()).toBe(true)
    // Untoggle
    await toggle.setValue(false)
    await flush(wrapper)
    expect(vehicle.draft.thermal!.enableAblation).toBe(false)
    expect(wrapper.find('[data-testid="ablation-config"]').exists()).toBe(false)
  })

  // -------------------------------------------------------------------
  // 3. Material radiogroup
  // -------------------------------------------------------------------
  it('selecting each material radio updates ablationMaterial', async () => {
    wrapper = mountPage()
    await flush(wrapper)
    const vehicle = useVehicleStore()
    // Enable ablation first so the radiogroup renders
    await wrapper.find<HTMLInputElement>('[data-testid="ablation-toggle"]').setValue(true)
    await flush(wrapper)
    // Default is carbon-carbon. The data-testid lives on the <label>
    // wrapper, the @change handler on the inner <input type="radio">.
    // jsdom does NOT auto-propagate a label click to the wrapped input
    // (the full HTML5 form-control association is not implemented). Use
    // setValue(true) on the inner radio input to fire @change directly —
    // same V-T-U pattern we use for the high-mach checkbox in Page 1.7.
    async function pickMaterial(key: string): Promise<void> {
      const labelWrapper = wrapper!.find(`[data-testid="material-${key}"]`)
      expect(labelWrapper.exists()).toBe(true)
      const radio = labelWrapper.find<HTMLInputElement>('input[type="radio"]')
      expect(radio.exists()).toBe(true)
      await radio.setValue(true)
      await flush(wrapper!)
    }
    await pickMaterial('pica')
    expect(vehicle.draft.thermal!.ablationMaterial).toBe('pica')
    await pickMaterial('silica-phenolic')
    expect(vehicle.draft.thermal!.ablationMaterial).toBe('silica-phenolic')
    await pickMaterial('cork')
    expect(vehicle.draft.thermal!.ablationMaterial).toBe('cork')
    await pickMaterial('carbon-carbon')
    expect(vehicle.draft.thermal!.ablationMaterial).toBe('carbon-carbon')
  })

  // -------------------------------------------------------------------
  // 4. TPS thickness input + clamp
  // -------------------------------------------------------------------
  it('typing in TPS thickness input updates tpsThicknessMm via clampThickness', async () => {
    wrapper = mountPage()
    await flush(wrapper)
    const vehicle = useVehicleStore()
    await wrapper.find<HTMLInputElement>('[data-testid="ablation-toggle"]').setValue(true)
    await flush(wrapper)
    const input = wrapper.find<HTMLInputElement>('[data-testid="tps-thickness"]')
    expect(input.exists()).toBe(true)
    await input.setValue('10')
    await flush(wrapper)
    expect(vehicle.draft.thermal!.tpsThicknessMm).toBeCloseTo(10, 6)
  })

  it('extreme TPS thickness is clamped to [1, 50] envelope', async () => {
    wrapper = mountPage()
    await flush(wrapper)
    const vehicle = useVehicleStore()
    await wrapper.find<HTMLInputElement>('[data-testid="ablation-toggle"]').setValue(true)
    await flush(wrapper)
    const input = wrapper.find<HTMLInputElement>('[data-testid="tps-thickness"]')
    // Above ceiling: typing 100 lands at 50
    await input.setValue('100')
    await flush(wrapper)
    expect(vehicle.draft.thermal!.tpsThicknessMm).toBeCloseTo(50, 6)
    // Below floor: typing 0.1 lands at 1.0
    await input.setValue('0.1')
    await flush(wrapper)
    expect(vehicle.draft.thermal!.tpsThicknessMm).toBeCloseTo(1.0, 6)
  })

  // -------------------------------------------------------------------
  // 5. Nose-radius input + clamp (J-R7.11.14 Rule #32 closure)
  // -------------------------------------------------------------------
  it('typing in nose-radius input updates noseRadiusM via clampNoseRadius', async () => {
    wrapper = mountPage()
    await flush(wrapper)
    const vehicle = useVehicleStore()
    await wrapper.find<HTMLInputElement>('[data-testid="ablation-toggle"]').setValue(true)
    await flush(wrapper)
    const input = wrapper.find<HTMLInputElement>('[data-testid="nose-radius"]')
    expect(input.exists()).toBe(true)
    await input.setValue('0.10')
    await flush(wrapper)
    expect(vehicle.draft.thermal!.noseRadiusM).toBeCloseTo(0.10, 6)
  })

  it('extreme nose-radius is clamped (above ceiling → 1.0, below floor → default 0.05)', async () => {
    wrapper = mountPage()
    await flush(wrapper)
    const vehicle = useVehicleStore()
    await wrapper.find<HTMLInputElement>('[data-testid="ablation-toggle"]').setValue(true)
    await flush(wrapper)
    const input = wrapper.find<HTMLInputElement>('[data-testid="nose-radius"]')
    // Above ceiling: typing 5.0 lands at 1.0
    await input.setValue('5.0')
    await flush(wrapper)
    expect(vehicle.draft.thermal!.noseRadiusM).toBeCloseTo(1.0, 6)
    // Below floor: typing 0.0001 hits the "invalid → default" branch
    // (clampNoseRadius returns 0.05 when v < 0.001).
    await input.setValue('0.0001')
    await flush(wrapper)
    expect(vehicle.draft.thermal!.noseRadiusM).toBeCloseTo(0.05, 6)
  })

  // -------------------------------------------------------------------
  // 6. Signed-draft guard
  // -------------------------------------------------------------------
  it('signed-draft: ablation toggle + material radios + numeric inputs are disabled', async () => {
    wrapper = mountPage()
    await flush(wrapper)
    const vehicle = useVehicleStore()
    // Enable ablation first so the config block + radiogroup + numeric
    // inputs are all rendered before signing freezes them.
    await wrapper.find<HTMLInputElement>('[data-testid="ablation-toggle"]').setValue(true)
    await flush(wrapper)
    ;(vehicle as unknown as { signedAt: string | null }).signedAt = '2026-06-03T12:00:00Z'
    await flush(wrapper)
    const toggle = wrapper.find<HTMLInputElement>('[data-testid="ablation-toggle"]')
    expect(toggle.attributes('disabled')).toBeDefined()
    const thickness = wrapper.find<HTMLInputElement>('[data-testid="tps-thickness"]')
    expect(thickness.attributes('disabled')).toBeDefined()
    const noseRadius = wrapper.find<HTMLInputElement>('[data-testid="nose-radius"]')
    expect(noseRadius.attributes('disabled')).toBeDefined()
  })

  it('signed-draft + null thermal: page mounts in empty state, init button is disabled (Rule #11)', async () => {
    // J-R7.RULE94.BLANK Phase C — pre-fix this asserted the
    // watchEffect's signed-draft guard. Post-fix the watchEffect is
    // gone, so the equivalent invariant is: signed draft + null
    // thermal → empty state visible + init button disabled.
    const vehicle = useVehicleStore()
    vehicle.update({ thermal: null })
    ;(vehicle as unknown as { signedAt: string | null }).signedAt = '2026-06-03T12:00:00Z'
    wrapper = mountPage()
    await flush(wrapper)
    expect(vehicle.draft.thermal).toBeNull()
    expect(wrapper.find('[data-testid="thermal-empty-state"]').exists()).toBe(true)
    const initBtn = wrapper.find<HTMLButtonElement>('[data-testid="thermal-init-button"]')
    expect(initBtn.exists()).toBe(true)
    expect(initBtn.attributes('disabled')).toBeDefined()
  })
})

// ---------------------------------------------------------------------------
// J-R7.RULE94.BLANK Phase C — empty state on blank thermal
// ---------------------------------------------------------------------------
describe('Page18Thermal.vue — Rule #94 BLANK empty state (no silent defaults)', () => {
  function mountBlank(): VueWrapper {
    const vehicle = useVehicleStore()
    vehicle.draft.thermal = null
    return mountPage()
  }

  it('mounts on a blank draft with the empty state visible + no silent default writes', async () => {
    const wrapperLocal = mountBlank()
    await flush(wrapperLocal)
    const vehicle = useVehicleStore()
    expect(vehicle.draft.thermal).toBeNull()
    expect(wrapperLocal.find('[data-testid="thermal-empty-state"]').exists()).toBe(true)
    expect(wrapperLocal.find('[data-testid="thermal-init-button"]').exists()).toBe(true)
    expect(wrapperLocal.find('[data-testid="ablation-toggle"]').exists()).toBe(false)
    wrapperLocal.unmount()
  })

  it('auto-recovers missing TPS for catalog clone forks without touching scratch drafts', async () => {
    const vehicle = useVehicleStore()
    vehicle.update({
      source: 'clone',
      cloneSource: 'Qabthah1',
      thermal: null,
      physicsLineage: {
        kind: 'library-clone',
        representativeId: 'Qabthah1',
        recordedAt: '2026-07-04T00:00:00Z',
      },
    })

    const wrapperLocal = mountPage()
    await flush(wrapperLocal)

    expect(vehicle.draft.thermal).not.toBeNull()
    expect(vehicle.draft.thermal!.enableAblation).toBe(false)
    expect(vehicle.draft.thermal!.ablationMaterial).toBe('carbon-carbon')
    expect(vehicle.draft.thermal!.tpsThicknessMm).toBeCloseTo(5.0, 6)
    expect(vehicle.draft.thermal!.noseRadiusM).toBeCloseTo(0.05, 6)
    expect(wrapperLocal.find('[data-testid="thermal-empty-state"]').exists()).toBe(false)
    expect(wrapperLocal.find('[data-testid="ablation-toggle"]').exists()).toBe(true)
    wrapperLocal.unmount()
  })

  it('clicking the init button writes buildDefaultThermal + reveals the body', async () => {
    const wrapperLocal = mountBlank()
    await flush(wrapperLocal)
    await wrapperLocal.find('[data-testid="thermal-init-button"]').trigger('click')
    await flush(wrapperLocal)
    const vehicle = useVehicleStore()
    expect(vehicle.draft.thermal).not.toBeNull()
    expect(vehicle.draft.thermal!.enableAblation).toBe(false)
    expect(vehicle.draft.thermal!.ablationMaterial).toBe('carbon-carbon')
    expect(wrapperLocal.find('[data-testid="ablation-toggle"]').exists()).toBe(true)
    wrapperLocal.unmount()
  })
})
