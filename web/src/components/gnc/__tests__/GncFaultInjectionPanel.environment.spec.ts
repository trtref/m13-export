// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/gnc/__tests__/GncFaultInjectionPanel.environment.spec.ts
//
// J-FAULT.10 (Phase 10, 2026-06-07) — Vue mount tests for the Environment
// fault group (I.1 wind_gust + I.2 thermal_layer + I.3 emi_interference
// + I.4 solar_flare). Sibling of the Communications + Power + FCS specs.
//
// Contract (mirror of the Power spec):
//   * Rule #94 — fields hidden by default (panel collapsed, sub-fault
//     fields appear only on per-fault toggle)
//   * Rule #20 — gnc.draft.environmentFault stays null until the
//     operator enables a sub-fault (no seed on mount)
//   * Rule #36 — every enabled sub-fault writes a sensible seed
//     matching the operator-facing UI (no fabricated defaults)
//   * Rule #14 — the seed shape mirrors the Pydantic alias names
//     (tStartS / tEndS / durationS / gustNorthMps / densityMultiplier /
//     transitionAltitudeM / noiseFloorDB / severity / channel)

import { mount } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { beforeEach, describe, expect, it } from 'vitest'

import GncFaultInjectionPanel from '../GncFaultInjectionPanel.vue'
import { useGncStore } from '@/stores/useGncStore'

beforeEach(() => {
  setActivePinia(createPinia())
  if (typeof localStorage !== 'undefined') localStorage.clear()
})

async function open(w: any): Promise<void> {
  const root = w.find('details[data-state="root"]')
  if (root.exists()) {
    ;(root.element as HTMLDetailsElement).open = true
    await w.vm.$nextTick()
  }
}

// ── Rule #94 — collapsed-by-default + Rule #20 baseline ─────────────

describe('GncFaultInjectionPanel — Environment group (J-FAULT.10)', () => {
  it('Environment group exists with data-fault-group="environment"', async () => {
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    expect(w.find('[data-fault-group="environment"]').exists()).toBe(true)
  })

  it('does not seed gnc.draft.environmentFault on mount (Rule #20 byte-exact)', () => {
    const store = useGncStore()
    expect(store.draft.environmentFault).toBeFalsy()
    mount(GncFaultInjectionPanel)
    expect(store.draft.environmentFault).toBeFalsy()
  })
})

// ── I.1 wind_gust ───────────────────────────────────────────────────

describe('I.1 wind_gust', () => {
  it('enabling writes the 15 m/s northward max-Q gust default', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    await w.find('[data-field="wind-gust-enable"]').setValue(true)
    expect(store.draft.environmentFault?.windGust).toEqual({
      tStartS: 10.0,
      durationS: 5.0,
      gustNorthMps: 15.0,
      gustEastMps: 0.0,
      gustDownMps: 0.0,
    })
  })

  it('reveals all 5 input fields when enabled', async () => {
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    expect(w.find('[data-field="wind-gust-t-start-s"]').exists()).toBe(false)
    await w.find('[data-field="wind-gust-enable"]').setValue(true)
    expect(w.find('[data-field="wind-gust-t-start-s"]').exists()).toBe(true)
    expect(w.find('[data-field="wind-gust-duration-s"]').exists()).toBe(true)
    expect(w.find('[data-field="wind-gust-gust-north-mps"]').exists()).toBe(true)
    expect(w.find('[data-field="wind-gust-gust-east-mps"]').exists()).toBe(true)
    expect(w.find('[data-field="wind-gust-gust-down-mps"]').exists()).toBe(true)
  })

  it('disabling clears the sub-fault back to null', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    const cb = w.find('[data-field="wind-gust-enable"]')
    await cb.setValue(true)
    expect(store.draft.environmentFault?.windGust).not.toBeNull()
    await cb.setValue(false)
    expect(store.draft.environmentFault?.windGust).toBeNull()
  })
})

// ── I.2 thermal_layer ───────────────────────────────────────────────

describe('I.2 thermal_layer', () => {
  it('enabling writes the 8 km / 0.85 multiplier density-drop default', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    await w.find('[data-field="thermal-layer-enable"]').setValue(true)
    expect(store.draft.environmentFault?.thermalLayer).toEqual({
      tStartS: 0.0,
      durationS: 30.0,
      transitionAltitudeM: 8000.0,
      densityMultiplier: 0.85,
    })
  })

  it('reveals all 4 input fields when enabled', async () => {
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    expect(w.find('[data-field="thermal-layer-t-start-s"]').exists()).toBe(false)
    await w.find('[data-field="thermal-layer-enable"]').setValue(true)
    expect(w.find('[data-field="thermal-layer-t-start-s"]').exists()).toBe(true)
    expect(w.find('[data-field="thermal-layer-duration-s"]').exists()).toBe(true)
    expect(w.find('[data-field="thermal-layer-transition-altitude-m"]').exists()).toBe(true)
    expect(w.find('[data-field="thermal-layer-density-multiplier"]').exists()).toBe(true)
  })

  it('disabling clears the sub-fault back to null', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    const cb = w.find('[data-field="thermal-layer-enable"]')
    await cb.setValue(true)
    expect(store.draft.environmentFault?.thermalLayer).not.toBeNull()
    await cb.setValue(false)
    expect(store.draft.environmentFault?.thermalLayer).toBeNull()
  })
})

// ── I.3 emi_interference ────────────────────────────────────────────

describe('I.3 emi_interference', () => {
  it('enabling writes the 5-15 s / all-channel / 40 dB EW default', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    await w.find('[data-field="emi-interference-enable"]').setValue(true)
    expect(store.draft.environmentFault?.emiInterference).toEqual({
      tStartS: 5.0,
      tEndS: 15.0,
      channel: 'all',
      noiseFloorDB: 40.0,
    })
  })

  it('reveals all 4 input fields (incl. <select> channel) when enabled', async () => {
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    expect(w.find('[data-field="emi-interference-t-start-s"]').exists()).toBe(false)
    await w.find('[data-field="emi-interference-enable"]').setValue(true)
    expect(w.find('[data-field="emi-interference-t-start-s"]').exists()).toBe(true)
    expect(w.find('[data-field="emi-interference-t-end-s"]').exists()).toBe(true)
    const channel = w.find('[data-field="emi-interference-channel"]')
    expect(channel.exists()).toBe(true)
    expect(channel.element.tagName.toLowerCase()).toBe('select')
    expect(w.find('[data-field="emi-interference-noise-floor-db"]').exists()).toBe(true)
  })

  it('disabling clears the sub-fault back to null', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    const cb = w.find('[data-field="emi-interference-enable"]')
    await cb.setValue(true)
    expect(store.draft.environmentFault?.emiInterference).not.toBeNull()
    await cb.setValue(false)
    expect(store.draft.environmentFault?.emiInterference).toBeNull()
  })
})

// ── I.4 solar_flare ─────────────────────────────────────────────────

describe('I.4 solar_flare', () => {
  it('enabling writes the 120 s / 0.5 severity X-class default', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    await w.find('[data-field="solar-flare-enable"]').setValue(true)
    expect(store.draft.environmentFault?.solarFlare).toEqual({
      tStartS: 0.0,
      durationS: 120.0,
      severity: 0.5,
    })
  })

  it('reveals all 3 input fields when enabled', async () => {
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    expect(w.find('[data-field="solar-flare-t-start-s"]').exists()).toBe(false)
    await w.find('[data-field="solar-flare-enable"]').setValue(true)
    expect(w.find('[data-field="solar-flare-t-start-s"]').exists()).toBe(true)
    expect(w.find('[data-field="solar-flare-duration-s"]').exists()).toBe(true)
    expect(w.find('[data-field="solar-flare-severity"]').exists()).toBe(true)
  })

  it('disabling clears the sub-fault back to null', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    const cb = w.find('[data-field="solar-flare-enable"]')
    await cb.setValue(true)
    expect(store.draft.environmentFault?.solarFlare).not.toBeNull()
    await cb.setValue(false)
    expect(store.draft.environmentFault?.solarFlare).toBeNull()
  })
})

// ── EnvironmentFault holder semantics ───────────────────────────────

describe('EnvironmentFault holder', () => {
  it('chained sub-faults arm independently (4-way independence)', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    // Arm 3 of the 4 (skip thermal_layer to prove the 4th stays null).
    await w.find('[data-field="wind-gust-enable"]').setValue(true)
    await w.find('[data-field="emi-interference-enable"]').setValue(true)
    await w.find('[data-field="solar-flare-enable"]').setValue(true)
    expect(store.draft.environmentFault?.windGust).not.toBeNull()
    expect(store.draft.environmentFault?.thermalLayer).toBeNull()
    expect(store.draft.environmentFault?.emiInterference).not.toBeNull()
    expect(store.draft.environmentFault?.solarFlare).not.toBeNull()
  })
})
