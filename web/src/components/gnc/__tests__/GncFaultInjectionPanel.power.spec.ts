// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/gnc/__tests__/GncFaultInjectionPanel.power.spec.ts
//
// J-FAULT.8 (Phase 8, 2026-06-07) — Vue mount tests for the Power
// fault group (G.1 battery_sag + G.2 bus_undervoltage + G.3
// power_surge). Sibling of the Communications + FCS specs.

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

describe('GncFaultInjectionPanel — Power group (J-FAULT.8)', () => {
  it('Power group exists with data-fault-group="power"', async () => {
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    expect(w.find('[data-fault-group="power"]').exists()).toBe(true)
  })

  it('does not seed gnc.draft.powerFault on mount (Rule #20 byte-exact)', () => {
    const store = useGncStore()
    expect(store.draft.powerFault).toBeFalsy()
    mount(GncFaultInjectionPanel)
    expect(store.draft.powerFault).toBeFalsy()
  })
})

// ── G.1 battery_sag ─────────────────────────────────────────────────

describe('G.1 battery_sag', () => {
  it('enabling writes the 4-cell LiPo default discharge curve', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    await w.find('[data-field="battery-sag-enable"]').setValue(true)
    expect(store.draft.powerFault?.batterySag).toMatchObject({
      tStartS: 0.0,
      tEndS: 10.0,
      vStartV: 12.6,
      vEndV: 9.6,
      cellsFailed: 0,
    })
  })

  it('reveals all 5 input fields when enabled', async () => {
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    await w.find('[data-field="battery-sag-enable"]').setValue(true)
    expect(w.find('[data-field="battery-sag-t-start-s"]').exists()).toBe(true)
    expect(w.find('[data-field="battery-sag-v-start-v"]').exists()).toBe(true)
    expect(w.find('[data-field="battery-sag-v-end-v"]').exists()).toBe(true)
    expect(w.find('[data-field="battery-sag-cells-failed"]').exists()).toBe(true)
  })

  it('disabling clears the sub-fault back to null', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    const cb = w.find('[data-field="battery-sag-enable"]')
    await cb.setValue(true)
    expect(store.draft.powerFault?.batterySag).not.toBeNull()
    await cb.setValue(false)
    expect(store.draft.powerFault?.batterySag).toBeNull()
  })
})

// ── G.2 bus_undervoltage ───────────────────────────────────────────

describe('G.2 bus_undervoltage', () => {
  it('enabling writes the 8.0 V brownout default', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    await w.find('[data-field="bus-undervoltage-enable"]').setValue(true)
    expect(store.draft.powerFault?.busUndervoltage).toMatchObject({
      tStartS: 1.0,
      tEndS: 5.0,
      vBrownoutV: 8.0,
    })
  })
})

// ── G.3 power_surge ────────────────────────────────────────────────

describe('G.3 power_surge', () => {
  it('enabling writes the 10 ms / 4 V capacitive spike default', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    await w.find('[data-field="power-surge-enable"]').setValue(true)
    expect(store.draft.powerFault?.powerSurge).toMatchObject({
      tStartS: 1.0,
      durationS: 0.01,
      surgeMagnitudeV: 4.0,
    })
  })

  it('reveals durationS + surgeMagnitudeV inputs when enabled', async () => {
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    await w.find('[data-field="power-surge-enable"]').setValue(true)
    expect(w.find('[data-field="power-surge-duration-s"]').exists()).toBe(true)
    expect(w.find('[data-field="power-surge-magnitude-v"]').exists()).toBe(true)
  })
})

// ── PowerFault holder semantics ────────────────────────────────────

describe('PowerFault holder', () => {
  it('chained sub-faults arm independently', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    await w.find('[data-field="battery-sag-enable"]').setValue(true)
    await w.find('[data-field="power-surge-enable"]').setValue(true)
    expect(store.draft.powerFault?.batterySag).not.toBeNull()
    expect(store.draft.powerFault?.busUndervoltage).toBeNull()
    expect(store.draft.powerFault?.powerSurge).not.toBeNull()
  })
})
