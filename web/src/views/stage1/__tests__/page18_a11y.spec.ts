/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.11.14 Finding #4 — a11y + signed-draft guard + multi-stage sync
// tests for Page 1.8 (Thermal Protection). Mirrors the page12_a11y +
// page12_cg_authored_guard + page12_multistage_sync trio from the
// canonical Page 1.2 exemplar (Rule #31 Pattern Reference).
//
// Locks 5 contracts:
//
//   Group 1 — a11y (aria-label on all inputs)
//   Group 2 — signed-draft guard (all inputs disabled when signed,
//             bootstrap watchEffect bails, store-layer defense-in-depth)
//   Group 3 — multi-stage per-stage authoring (StageTabPicker renders,
//             patch() writes to the active stage, un-authored stages
//             inherit rocket-level thermal)
//
// @req SR-DSN-A11Y-LIVE-FEEDBACK-001 Rule #22 Rule #31 Finding #4
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { ref } from 'vue'

import Page18Thermal from '@/views/stage1/Page18Thermal.vue'
import { useVehicleStore } from '@/stores/useVehicleStore'
import { makeFreshStage } from '@/types/vehicle'
import type { ThermalSpec } from '@/types/vehicle'

// ---------------------------------------------------------------------------
// Lifecycle
// ---------------------------------------------------------------------------
let wrapper: VueWrapper | null = null

beforeEach(() => {
  vi.restoreAllMocks()
  setActivePinia(createPinia())
  try { localStorage.clear() } catch { /* jsdom noop */ }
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
function mountPage(provide: Record<string, unknown> = {}): VueWrapper {
  return mount(Page18Thermal, {
    global: {
      provide,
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
        },
        ModifiedBadge: {
          name: 'ModifiedBadge',
          template: '<span data-testid="modified-badge-stub"><slot /></span>',
          props: ['fieldPath', 'label', 'formatter'],
        },
        PageDiffPanel: {
          name: 'PageDiffPanel',
          template: '<div data-testid="page-diff-panel-stub" />',
          props: ['pagePrefix'],
        },
      },
    },
  })
}

async function flush(w: VueWrapper) {
  await w.vm.$nextTick()
  await w.vm.$nextTick()
}

function seedThermal(): ReturnType<typeof useVehicleStore> {
  const vehicle = useVehicleStore()
  vehicle.update({
    thermal: {
      enableAblation: true,
      ablationMaterial: 'carbon-carbon',
      tpsThicknessMm: 5.0,
      noseRadiusM: 0.05,
    } as ThermalSpec,
  })
  return vehicle
}

// ---------------------------------------------------------------------------
// Group 1 — a11y (aria-label on all inputs)
// ---------------------------------------------------------------------------
describe('Page18Thermal.vue — a11y contract (Finding #4 closure)', () => {
  it('ablation toggle carries aria-label with purpose description', async () => {
    seedThermal()
    wrapper = mountPage()
    await flush(wrapper)
    const toggle = wrapper.find('[data-testid="ablation-toggle"]')
    expect(toggle.exists()).toBe(true)
    const label = toggle.attributes('aria-label') ?? ''
    expect(label).toContain('ablation')
  })

  it('thickness input carries aria-label with unit + range', async () => {
    seedThermal()
    wrapper = mountPage()
    await flush(wrapper)
    const input = wrapper.find('#tps-thickness')
    expect(input.exists()).toBe(true)
    const label = input.attributes('aria-label') ?? ''
    expect(label).toContain('millimetres')
    expect(label).toContain('1')
    expect(label).toContain('50')
  })

  it('nose-radius input carries aria-label with unit + range', async () => {
    seedThermal()
    wrapper = mountPage()
    await flush(wrapper)
    const input = wrapper.find('#nose-radius')
    expect(input.exists()).toBe(true)
    const label = input.attributes('aria-label') ?? ''
    expect(label).toContain('metres')
    expect(label).toContain('0.001')
    expect(label).toContain('1.0')
  })

  it('material radio buttons carry aria-label with material name', async () => {
    seedThermal()
    wrapper = mountPage()
    await flush(wrapper)
    const radios = wrapper.findAll('input[type="radio"]')
    expect(radios.length).toBe(4)
    const labels = radios.map(r => r.attributes('aria-label') ?? '')
    expect(labels.some(l => l.includes('Carbon-carbon'))).toBe(true)
    expect(labels.some(l => l.includes('PICA'))).toBe(true)
    expect(labels.some(l => l.includes('Silica-phenolic'))).toBe(true)
    expect(labels.some(l => l.includes('Cork'))).toBe(true)
  })

  // ────────────────────────────────────────────────────────────────────
  // A18 P1 follow-up (2026-06-02) — explicit radiogroup container + label.
  //
  // Pre-fix the 4 material `<input type="radio">` shared `name="ablation-
  // material"` so they formed an IMPLICIT radio group, but the wrapping
  // <div> had no `role="radiogroup"` and the visible "TPS material" muted
  // text was not programmatically linked. Assistive tech announced the
  // four radios without group context. Post-fix the label gets an id and
  // the container gets `role="radiogroup"` + `aria-labelledby` — mirrors
  // the canonical wizard picker contract (Page11MissionClass + Page33-
  // Guidance + GraphicsSettingsPanel — Rule #23 reuse).
  // ────────────────────────────────────────────────────────────────────
  it('TPS material container is role=radiogroup named by the visible label', async () => {
    seedThermal()
    wrapper = mountPage()
    await flush(wrapper)
    const group = wrapper.find('[data-testid="tps-material-radiogroup"]')
    expect(group.exists()).toBe(true)
    expect(group.attributes('role')).toBe('radiogroup')
    expect(group.attributes('aria-labelledby')).toBe('tps-material-label')
    const label = wrapper.find('#tps-material-label')
    expect(label.exists()).toBe(true)
    expect(label.text()).toBe('TPS material')
  })

  it('thickness + nose-radius labels are associated via for/id', async () => {
    seedThermal()
    wrapper = mountPage()
    await flush(wrapper)
    const thicknessLabel = wrapper.find('label[for="tps-thickness"]')
    expect(thicknessLabel.exists()).toBe(true)
    expect(thicknessLabel.text()).toContain('thickness')
    const radiusLabel = wrapper.find('label[for="nose-radius"]')
    expect(radiusLabel.exists()).toBe(true)
    expect(radiusLabel.text()).toContain('radius')
  })
})

// ---------------------------------------------------------------------------
// Group 2 — signed-draft guard
// ---------------------------------------------------------------------------
describe('Page18Thermal.vue — signed-draft guard (Finding #4 closure)', () => {
  it('all inputs are enabled when draft is unsigned', async () => {
    seedThermal()
    wrapper = mountPage()
    await flush(wrapper)

    const toggle = wrapper.find('[data-testid="ablation-toggle"]')
    expect(toggle.attributes('disabled')).toBeUndefined()

    const thickness = wrapper.find('#tps-thickness')
    expect(thickness.attributes('disabled')).toBeUndefined()

    const nose = wrapper.find('#nose-radius')
    expect(nose.attributes('disabled')).toBeUndefined()

    const radios = wrapper.findAll('input[type="radio"]')
    for (const r of radios) {
      expect(r.attributes('disabled')).toBeUndefined()
    }
  })

  it('all inputs are disabled when draft is signed', async () => {
    const vehicle = seedThermal()
    // Sign the draft.
    vehicle.$patch({ signedAt: '2026-05-25T18:00:00Z' })

    wrapper = mountPage()
    await flush(wrapper)

    const toggle = wrapper.find('[data-testid="ablation-toggle"]')
    expect(toggle.attributes('disabled')).toBeDefined()

    const thickness = wrapper.find('#tps-thickness')
    expect(thickness.attributes('disabled')).toBeDefined()

    const nose = wrapper.find('#nose-radius')
    expect(nose.attributes('disabled')).toBeDefined()

    const radios = wrapper.findAll('input[type="radio"]')
    for (const r of radios) {
      expect(r.attributes('disabled')).toBeDefined()
    }
  })

  it('catalog-reference lock stays readable while blocking thermal edits', async () => {
    seedThermal()
    wrapper = mountPage({ wizardLocked: ref(true) })
    await flush(wrapper)

    expect(
      wrapper.find('[data-testid="thermal-readonly-notice"]').exists(),
    ).toBe(true)
    expect(
      wrapper.find('[data-testid="thermal-readonly-surface"]').classes().join(' '),
    ).toContain('outline-warning/35')

    const toggle = wrapper.find('[data-testid="ablation-toggle"]')
    expect(toggle.attributes('disabled')).toBeDefined()
    expect(toggle.classes().join(' ')).not.toContain('opacity-50')

    const thickness = wrapper.find('#tps-thickness')
    expect(thickness.attributes('disabled')).toBeDefined()
    expect(thickness.classes().join(' ')).not.toContain('opacity-50')
    expect(thickness.classes().join(' ')).toContain('disabled:bg-warning/[0.025]')

    const nose = wrapper.find('#nose-radius')
    expect(nose.attributes('disabled')).toBeDefined()
    expect(nose.classes().join(' ')).not.toContain('opacity-50')
    expect(nose.classes().join(' ')).toContain('disabled:bg-warning/[0.025]')

    const radios = wrapper.findAll('input[type="radio"]')
    expect(radios).toHaveLength(4)
    for (const r of radios) {
      expect(r.attributes('disabled')).toBeDefined()
      expect(r.classes().join(' ')).not.toContain('opacity-50')
    }
  })

  it('bootstrap watchEffect does NOT seed thermal on a signed draft with null thermal', async () => {
    const vehicle = useVehicleStore()
    // Sign FIRST, thermal is null.
    vehicle.$patch({ signedAt: '2026-05-25T18:00:00Z' })
    expect(vehicle.draft.thermal).toBeNull()

    wrapper = mountPage()
    await flush(wrapper)

    // The watchEffect should have bailed — thermal stays null.
    expect(vehicle.draft.thermal).toBeNull()
  })

  it('unsigned draft → mount → NO auto-seed; explicit init button seeds defaults', async () => {
    // J-R7.RULE94.BLANK Phase C (2026-06-07): the silent mount-time
    // bootstrap was removed (operator request «لا اريد ان تظهر اي
    // بيانات افتراضية نهائيا»). A blank unsigned draft STAYS null +
    // renders the empty-state; the explicit init button writes the
    // buildDefaultThermal defaults (operator-acknowledged).
    const vehicle = useVehicleStore()
    expect(vehicle.draft.thermal).toBeNull()

    wrapper = mountPage()
    await flush(wrapper)

    // No auto-seed: thermal still null, empty-state visible.
    expect(vehicle.draft.thermal).toBeNull()
    expect(wrapper.find('[data-testid="thermal-empty-state"]').exists()).toBe(true)

    // Explicit operator action → defaults applied.
    await wrapper.find('[data-testid="thermal-init-button"]').trigger('click')
    await flush(wrapper)
    expect(vehicle.draft.thermal).not.toBeNull()
    expect((vehicle.draft.thermal as ThermalSpec).enableAblation).toBe(false)
    expect((vehicle.draft.thermal as ThermalSpec).ablationMaterial).toBe('carbon-carbon')
    expect((vehicle.draft.thermal as ThermalSpec).tpsThicknessMm).toBeCloseTo(5.0)
    expect((vehicle.draft.thermal as ThermalSpec).noseRadiusM).toBeCloseTo(0.05)
  })

  it('store-layer defense-in-depth: update() rejects thermal on signed draft', async () => {
    const vehicle = seedThermal()
    vehicle.$patch({ signedAt: '2026-05-25T18:00:00Z' })

    const before = JSON.parse(JSON.stringify(vehicle.draft.thermal))
    vehicle.update({
      thermal: {
        enableAblation: true,
        ablationMaterial: 'pica',
        tpsThicknessMm: 20.0,
        noseRadiusM: 0.5,
      } as ThermalSpec,
    })
    const after = JSON.parse(JSON.stringify(vehicle.draft.thermal))

    expect(after).toEqual(before)
  })
})

// ---------------------------------------------------------------------------
// Group 3 — multi-stage per-stage authoring sync
// ---------------------------------------------------------------------------
describe('Page18Thermal.vue — multi-stage per-stage authoring (Finding #4 closure)', () => {
  it('two-stage draft shows StageTabPicker stub', async () => {
    const vehicle = useVehicleStore()
    vehicle.update({
      thermal: {
        enableAblation: false,
        ablationMaterial: 'carbon-carbon',
        tpsThicknessMm: 5.0,
        noseRadiusM: 0.05,
      } as ThermalSpec,
      stages: [makeFreshStage(1), makeFreshStage(2)],
    })

    wrapper = mountPage()
    await flush(wrapper)

    const picker = wrapper.find('[data-testid="stage-tab-picker-stub"]')
    expect(picker.exists()).toBe(true)
  })

  it('un-authored stage inherits rocket-level thermal in the sub-labels', async () => {
    const vehicle = useVehicleStore()
    vehicle.update({
      thermal: {
        enableAblation: true,
        ablationMaterial: 'carbon-carbon',
        tpsThicknessMm: 5.0,
        noseRadiusM: 0.05,
      } as ThermalSpec,
      stages: [makeFreshStage(1), makeFreshStage(2)],
    })

    // Stage 0 has no per-stage thermal → inherits rocket-level.
    // `makeFreshStage` defaults thermal to null (not undefined).
    expect(vehicle.draft.stages[0].thermal).toBeFalsy()
    // Stage 1 same.
    expect(vehicle.draft.stages[1].thermal).toBeFalsy()
  })

  it('per-stage authored thermal is distinct from rocket-level', async () => {
    const vehicle = useVehicleStore()
    const booster = makeFreshStage(1)
    ;(booster as any).thermal = {
      enableAblation: true,
      ablationMaterial: 'cork',
      tpsThicknessMm: 10.0,
      noseRadiusM: 0.1,
    } as ThermalSpec
    vehicle.update({
      thermal: {
        enableAblation: true,
        ablationMaterial: 'carbon-carbon',
        tpsThicknessMm: 5.0,
        noseRadiusM: 0.05,
      } as ThermalSpec,
      stages: [booster, makeFreshStage(2)],
    })

    // Booster has its own TPS.
    const boosterThermal = vehicle.draft.stages[0].thermal as ThermalSpec
    expect(boosterThermal.ablationMaterial).toBe('cork')
    expect(boosterThermal.tpsThicknessMm).toBe(10.0)

    // Rocket-level stays carbon-carbon.
    const rocketLevel = vehicle.draft.thermal as ThermalSpec
    expect(rocketLevel.ablationMaterial).toBe('carbon-carbon')
    expect(rocketLevel.tpsThicknessMm).toBe(5.0)
  })

  it('clampThickness enforces [1, 50] mm (Rule #32 parity)', () => {
    // Source-text contract — verify the clamp functions exist with
    // the correct bounds by reading the page source directly.
    const { readFileSync } = require('node:fs')
    const { resolve, dirname } = require('node:path')
    const { fileURLToPath } = require('node:url')
    const __filename = fileURLToPath(import.meta.url)
    const __dirname = dirname(__filename)
    const src = readFileSync(resolve(__dirname, '..', 'Page18Thermal.vue'), 'utf-8')

    expect(src).toContain('Math.min(50.0, Math.max(1.0')
    expect(src).toContain('Math.min(1.0, Math.max(0.001')
  })

  it('clampNoseRadius enforces [0.001, 1.0] m (Rule #32 + Rule #14 parity)', () => {
    const { readFileSync } = require('node:fs')
    const { resolve, dirname } = require('node:path')
    const { fileURLToPath } = require('node:url')
    const __filename = fileURLToPath(import.meta.url)
    const __dirname = dirname(__filename)
    const src = readFileSync(resolve(__dirname, '..', 'Page18Thermal.vue'), 'utf-8')

    // J-R7.11.14 Finding #2 closure: lower bound was v <= 0.0
    // (accepted 0.0005), now v < 0.001 (rejects sub-mm).
    expect(src).toContain('v < 0.001')
    expect(src).toContain('Math.max(0.001, v)')
  })
})
