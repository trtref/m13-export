// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/gnc/__tests__/GncFaultInjectionPanel.comms.spec.ts
//
// J-FAULT.7 (Phase 7, 2026-06-07) — Vue mount tests for the
// Communications fault group (F.1 can_bus_drop + F.2 uart_corruption
// + F.3 telemetry_loss + F.4 gps_spoofing + F.5 gps_jamming). Sibling
// of the FCS / Engine / Separation tests in this folder.
//
// Contract (mirror of the FCS spec):
//   * Rule #94 — fields hidden by default (panel collapsed, sub-fault
//     fields appear only on per-fault toggle)
//   * Rule #20 — gnc.draft.commsFault is null until the operator
//     enables a sub-fault
//   * Rule #36 — every enabled sub-fault writes a sensible seed
//     matching the operator-facing UI (no fabricated defaults)
//   * Rule #14 — the seed shape mirrors the Pydantic alias names
//     (tStartS / tEndS / busId / corruptionProb / channel / etc.)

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

describe('GncFaultInjectionPanel — Communications group (J-FAULT.7)', () => {
  it('Communications group exists with data-fault-group="comms"', async () => {
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    expect(w.find('[data-fault-group="comms"]').exists()).toBe(true)
  })

  it('does not seed gnc.draft.commsFault on mount (Rule #20 byte-exact)', () => {
    const store = useGncStore()
    expect(store.draft.commsFault).toBeFalsy()
    mount(GncFaultInjectionPanel)
    expect(store.draft.commsFault).toBeFalsy()
  })
})

// ── F.1 can_bus_drop ────────────────────────────────────────────────

describe('F.1 can_bus_drop', () => {
  it('enabling writes {tStartS: 1.0, tEndS: 5.0, busId: 0} seed', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    await w.find('[data-field="can-bus-drop-enable"]').setValue(true)
    expect(store.draft.commsFault?.canBusDrop).toEqual({
      tStartS: 1.0,
      tEndS: 5.0,
      busId: 0,
    })
  })

  it('disabling clears the sub-fault back to null', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    const cb = w.find('[data-field="can-bus-drop-enable"]')
    await cb.setValue(true)
    expect(store.draft.commsFault?.canBusDrop).not.toBeNull()
    await cb.setValue(false)
    expect(store.draft.commsFault?.canBusDrop).toBeNull()
  })

  it('reveals input fields only when enabled', async () => {
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    expect(w.find('[data-field="can-bus-drop-t-start-s"]').exists()).toBe(false)
    await w.find('[data-field="can-bus-drop-enable"]').setValue(true)
    expect(w.find('[data-field="can-bus-drop-t-start-s"]').exists()).toBe(true)
    expect(w.find('[data-field="can-bus-drop-bus-id"]').exists()).toBe(true)
  })
})

// ── F.2 uart_corruption ─────────────────────────────────────────────

describe('F.2 uart_corruption', () => {
  it('is disabled and does not author a fault without a runtime consumer', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    const toggle = w.find('[data-field="uart-corruption-enable"]')
    expect(toggle.attributes('disabled')).toBeDefined()
    await toggle.setValue(true)
    expect(store.draft.commsFault?.uartCorruption).toBeUndefined()
    expect(w.find('[data-field="uart-corruption-prob"]').exists()).toBe(false)
  })
})

// ── F.3 telemetry_loss ──────────────────────────────────────────────

describe('F.3 telemetry_loss', () => {
  it('enabling writes default channel="both" seed', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    await w.find('[data-field="telemetry-loss-enable"]').setValue(true)
    expect(store.draft.commsFault?.telemetryLoss).toMatchObject({
      tStartS: 1.0,
      tEndS: 5.0,
      channel: 'both',
    })
  })

  it('exposes channel <select> when enabled', async () => {
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    await w.find('[data-field="telemetry-loss-enable"]').setValue(true)
    const sel = w.find('[data-field="telemetry-loss-channel"]')
    expect(sel.exists()).toBe(true)
    expect(sel.element.tagName).toBe('SELECT')
  })
})

// ── F.4 gps_spoofing ────────────────────────────────────────────────

describe('F.4 gps_spoofing', () => {
  it('is disabled and does not author a fault without a runtime consumer', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    const toggle = w.find('[data-field="gps-spoofing-enable"]')
    expect(toggle.attributes('disabled')).toBeDefined()
    await toggle.setValue(true)
    expect(store.draft.commsFault?.gpsSpoofing).toBeUndefined()
  })
})

// ── F.5 gps_jamming ─────────────────────────────────────────────────

describe('F.5 gps_jamming', () => {
  it('is disabled and does not author a fault without a runtime consumer', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    const toggle = w.find('[data-field="gps-jamming-enable"]')
    expect(toggle.attributes('disabled')).toBeDefined()
    await toggle.setValue(true)
    expect(store.draft.commsFault?.gpsJamming).toBeUndefined()
  })
})

// ── Holder semantics ────────────────────────────────────────────────

describe('CommsFault holder', () => {
  it('arming multiple sub-faults persists each independently', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    await w.find('[data-field="can-bus-drop-enable"]').setValue(true)
    await w.find('[data-field="telemetry-loss-enable"]').setValue(true)
    expect(store.draft.commsFault?.canBusDrop).not.toBeNull()
    expect(store.draft.commsFault?.telemetryLoss).not.toBeNull()
    // Unselected sub-faults remain null
    expect(store.draft.commsFault?.uartCorruption).toBeNull()
    expect(store.draft.commsFault?.gpsSpoofing).toBeNull()
    expect(store.draft.commsFault?.gpsJamming).toBeNull()
  })
})
