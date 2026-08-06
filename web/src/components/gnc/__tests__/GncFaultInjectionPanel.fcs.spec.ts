// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/gnc/__tests__/GncFaultInjectionPanel.fcs.spec.ts
//
// J-FAULT.9 (Phase 9, 2026-06-07) — Vue mount tests for the FCS
// computer fault group (H.1 watchdog + H.2 math_nan + H.3 stack +
// H.4 wcet). Sibling of the sensor + engine + separation tests in
// `GncFaultInjectionPanel.spec.ts`.
//
// Memory ECC error is intentionally absent — that fault was removed
// permanently 2026-06-19 (host sim cannot model STM32H7 ECC).
//
// Contract:
//   * Rule #94 — fields hidden by default (panel collapsed, group
//     fields appear only on per-fault toggle)
//   * Rule #20 — gnc.draft.fcsFault is null until the operator
//     enables a sub-fault
//   * Rule #36 — every enabled sub-fault writes a sensible seed
//     into the draft (no fabricated UI defaults — the panel surface
//     matches the values that reach the wire)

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
  // Expand the <details> root so the FCS group fields are visible
  // (DOM is mounted regardless, but the checkboxes inside are
  // wrapped in a <details data-state="root"> we open programmatically).
  const root = w.find('details[data-state="root"]')
  if (root.exists()) {
    ;(root.element as HTMLDetailsElement).open = true
    await w.vm.$nextTick()
  }
}

// ── Rule #94 — collapsed-by-default ─────────────────────────────────

describe('GncFaultInjectionPanel — FCS group (J-FAULT.9)', () => {
  it('FCS group exists in the DOM with data-fault-group="fcs"', async () => {
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    expect(w.find('[data-fault-group="fcs"]').exists()).toBe(true)
  })

  it('does not seed gnc.draft.fcsFault on mount (Rule #20)', () => {
    const store = useGncStore()
    expect(store.draft.fcsFault).toBeFalsy()
    mount(GncFaultInjectionPanel)
    expect(store.draft.fcsFault).toBeFalsy()
  })
})

// ── H.1 watchdog_timeout — toggle + seed ────────────────────────────

describe('GncFaultInjectionPanel — H.1 watchdog_timeout', () => {
  it('enabling writes the default {tStartS: 5.0, recoveryDelayS: 0.1} seed', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    await w.find('[data-field="watchdog-timeout-enable"]').setValue(true)
    expect(store.draft.fcsFault?.watchdogTimeout).toEqual({
      tStartS: 5.0,
      recoveryDelayS: 0.1,
    })
  })

  it('disabling clears the watchdog block back to null', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    const cb = w.find('[data-field="watchdog-timeout-enable"]')
    await cb.setValue(true)
    expect(store.draft.fcsFault?.watchdogTimeout).not.toBeNull()
    await cb.setValue(false)
    expect(store.draft.fcsFault?.watchdogTimeout).toBeNull()
  })

  it('reveals tStartS + recoveryDelayS fields when enabled', async () => {
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    expect(w.find('[data-state="watchdog-fields"]').exists()).toBe(false)
    await w.find('[data-field="watchdog-timeout-enable"]').setValue(true)
    expect(w.find('[data-state="watchdog-fields"]').exists()).toBe(true)
    expect(w.find('[data-field="watchdog-t-start-s"]').exists()).toBe(true)
    expect(w.find('[data-field="watchdog-recovery-delay-s"]').exists()).toBe(true)
  })
})

// ── H.2 math_nan — toggle + seed + target select ────────────────────

describe('GncFaultInjectionPanel — H.2 math_nan', () => {
  it('enabling writes the default {tStartS: 5.0, target: "velocity"} seed', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    await w.find('[data-field="math-nan-enable"]').setValue(true)
    expect(store.draft.fcsFault?.mathNan).toEqual({
      tStartS: 5.0,
      target: 'velocity',
    })
  })

  it('exposes a target <select> with all 4 NanTarget options', async () => {
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    await w.find('[data-field="math-nan-enable"]').setValue(true)
    const sel = w.find('[data-field="math-nan-target"]')
    expect(sel.exists()).toBe(true)
    const opts = sel.findAll('option').map((o) => o.element.getAttribute('value'))
    expect(opts).toEqual(['position', 'velocity', 'attitude', 'angularRate'])
  })
})

// ── H.3 stack_overflow — toggle + 3 fields ──────────────────────────

describe('GncFaultInjectionPanel — H.3 stack_overflow', () => {
  it('enabling writes the default {tStartS:5, target:"control", recoveryTicks:10} seed', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    await w.find('[data-field="stack-overflow-enable"]').setValue(true)
    expect(store.draft.fcsFault?.stackOverflow).toEqual({
      tStartS: 5.0,
      target: 'control',
      recoveryTicks: 10,
    })
  })

  it('exposes all 4 StackOverflowTarget options', async () => {
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    await w.find('[data-field="stack-overflow-enable"]').setValue(true)
    const sel = w.find('[data-field="stack-overflow-target"]')
    const opts = sel.findAll('option').map((o) => o.element.getAttribute('value'))
    expect(opts).toEqual(['navigation', 'guidance', 'control', 'allocator'])
  })
})

// ── H.4 wcet_violation — toggle + mode select + 4 fields ────────────

describe('GncFaultInjectionPanel — H.4 wcet_violation', () => {
  it('enabling writes the default {delayFactor:2.0, affectedTicks:1, mode:"stretch"} seed', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    await w.find('[data-field="wcet-violation-enable"]').setValue(true)
    expect(store.draft.fcsFault?.wcetViolation).toEqual({
      tStartS: 5.0,
      delayFactor: 2.0,
      affectedTicks: 1,
      mode: 'stretch',
    })
  })

  it('exposes both WcetMode options', async () => {
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    await w.find('[data-field="wcet-violation-enable"]').setValue(true)
    const sel = w.find('[data-field="wcet-mode"]')
    const opts = sel.findAll('option').map((o) => o.element.getAttribute('value'))
    expect(opts).toEqual(['stretch', 'skip'])
  })
})

// ── Holder semantics + multi-fault arming + reset ───────────────────

describe('GncFaultInjectionPanel — _FaultFcs holder semantics', () => {
  it('arming H.1 only leaves the other 3 sub-faults null', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    await w.find('[data-field="watchdog-timeout-enable"]').setValue(true)
    const h = store.draft.fcsFault!
    expect(h.watchdogTimeout).not.toBeNull()
    expect(h.mathNan).toBeNull()
    expect(h.stackOverflow).toBeNull()
    expect(h.wcetViolation).toBeNull()
  })

  it('arming H.1 + H.2 + H.3 + H.4 produces a fully-armed holder', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    await w.find('[data-field="watchdog-timeout-enable"]').setValue(true)
    await w.find('[data-field="math-nan-enable"]').setValue(true)
    await w.find('[data-field="stack-overflow-enable"]').setValue(true)
    await w.find('[data-field="wcet-violation-enable"]').setValue(true)
    const h = store.draft.fcsFault!
    expect(h.watchdogTimeout).not.toBeNull()
    expect(h.mathNan).not.toBeNull()
    expect(h.stackOverflow).not.toBeNull()
    expect(h.wcetViolation).not.toBeNull()
  })

  it('resetAll clears the FCS holder back to null', async () => {
    const store = useGncStore()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    await w.find('[data-field="watchdog-timeout-enable"]').setValue(true)
    await w.find('[data-field="math-nan-enable"]').setValue(true)
    expect(store.draft.fcsFault).not.toBeNull()
    const reset = w.find('[data-action="reset-all"]')
    expect(reset.exists()).toBe(true)
    await reset.trigger('click')
    expect(store.draft.fcsFault).toBeNull()
  })
})
