// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/gnc/__tests__/GncFaultInjectionPanel.drop_tank_lateral_cg.spec.ts
//
// J-FAULT.5.WIDER-SWEEP (2026-06-08) — Vue mount tests for the D.7
// drop_tank_failure lateral CG asymmetry sub-toggle (operator-armed
// path; Rule #34 advisory_only, Rule #94 hidden-by-default).
//
// Contract:
//   * Rule #20 byte-exact: enabling D.7 alone does NOT pre-arm the
//     lateral CG sub-toggle (geometryOverride stays null). Existing
//     mount tests that arm D.7 with `tStartS` only continue to pass.
//   * Rule #94 operator-first: the CG sub-fields are hidden until the
//     sub-toggle is enabled (collapse-by-default).
//   * Rule #36 honest defaults: the seed (cgOffsetYM=0.3, cgOffsetZM=0)
//     matches the operator-facing tooltip envelope (tactical class).
//   * Rule #32 envelope clamps: ±2 m on both axes (UI mirrors the C++
//     + Pydantic envelope).
//   * Rule #14 wire shape: cgOffsetYM / cgOffsetZM camelCase aliases
//     match the Pydantic _DropTankFailureGeometryOverride snake_case
//     fields with populate_by_name=True.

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

async function armDropTankFailure(): Promise<void> {
  const store = useGncStore()
  store.update({
    separationFault: {
      asymmetric: null,
      boltFailure: null,
      fairingFailure: null,
      dropTankFailure: { tStartS: 60.0, geometryOverride: null },
    },
  } as any)
  await Promise.resolve()
}

describe('GncFaultInjectionPanel — D.7 lateral CG asymmetry (J-FAULT.5.WIDER-SWEEP)', () => {
  it('the sub-toggle exists when D.7 is armed', async () => {
    await armDropTankFailure()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    expect(
      w.find('[data-action="toggle-drop-tank-lateral-cg"]').exists(),
    ).toBe(true)
  })

  it('Rule #20 baseline — arming D.7 alone keeps geometryOverride null', async () => {
    await armDropTankFailure()
    const store = useGncStore()
    expect(store.draft.separationFault?.dropTankFailure?.geometryOverride).toBeNull()
  })

  it('Rule #94 collapse-by-default — CG offset fields hidden until sub-toggle enabled', async () => {
    await armDropTankFailure()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    expect(w.find('[data-field="drop-tank-cg-y"]').exists()).toBe(false)
    expect(w.find('[data-field="drop-tank-cg-z"]').exists()).toBe(false)
  })

  it('enabling the sub-toggle writes a sensible tactical-class default seed', async () => {
    await armDropTankFailure()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    await w.find('[data-action="toggle-drop-tank-lateral-cg"]').trigger('change')
    await w.vm.$nextTick()
    const store = useGncStore()
    const ov = store.draft.separationFault?.dropTankFailure?.geometryOverride
    expect(ov).not.toBeNull()
    // Rule #36 — 0.3 m right is the documented tactical envelope midpoint
    // (matches the AIM-7-class hint in the inline UI text); z defaults
    // to 0 because vertical CG drift is rare for drop-tanks.
    expect(ov?.cgOffsetYM).toBe(0.3)
    expect(ov?.cgOffsetZM).toBe(0)
  })

  it('enabling reveals both CG offset input fields', async () => {
    await armDropTankFailure()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    await w.find('[data-action="toggle-drop-tank-lateral-cg"]').trigger('change')
    await w.vm.$nextTick()
    await w.vm.$nextTick()
    expect(w.find('[data-field="drop-tank-cg-y"]').exists()).toBe(true)
    expect(w.find('[data-field="drop-tank-cg-z"]').exists()).toBe(true)
  })

  it('typing in cgOffsetYM writes the value back to the store (positive Y)', async () => {
    await armDropTankFailure()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    await w.find('[data-action="toggle-drop-tank-lateral-cg"]').trigger('change')
    await w.vm.$nextTick()
    await w.vm.$nextTick()
    const yInput = w.find('[data-field="drop-tank-cg-y"]')
    expect(yInput.exists()).toBe(true)
    await yInput.setValue(0.55)
    await w.vm.$nextTick()
    const store = useGncStore()
    expect(
      store.draft.separationFault?.dropTankFailure?.geometryOverride?.cgOffsetYM,
    ).toBeCloseTo(0.55, 6)
  })

  it('typing in cgOffsetZM writes the value back to the store (negative Z)', async () => {
    await armDropTankFailure()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    await w.find('[data-action="toggle-drop-tank-lateral-cg"]').trigger('change')
    await w.vm.$nextTick()
    await w.vm.$nextTick()
    const zInput = w.find('[data-field="drop-tank-cg-z"]')
    expect(zInput.exists()).toBe(true)
    await zInput.setValue(-0.12)
    await w.vm.$nextTick()
    const store = useGncStore()
    expect(
      store.draft.separationFault?.dropTankFailure?.geometryOverride?.cgOffsetZM,
    ).toBeCloseTo(-0.12, 6)
  })

  it('Rule #32 envelope clamp — out-of-range Y values are clamped to ±2 m', async () => {
    await armDropTankFailure()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    await w.find('[data-action="toggle-drop-tank-lateral-cg"]').trigger('change')
    await w.vm.$nextTick()
    await w.vm.$nextTick()
    const yInput = w.find('[data-field="drop-tank-cg-y"]')
    expect(yInput.exists()).toBe(true)
    // Out-of-range positive
    await yInput.setValue(5)
    const store = useGncStore()
    expect(
      store.draft.separationFault?.dropTankFailure?.geometryOverride?.cgOffsetYM,
    ).toBe(2)
    // Out-of-range negative
    await yInput.setValue(-100)
    expect(
      store.draft.separationFault?.dropTankFailure?.geometryOverride?.cgOffsetYM,
    ).toBe(-2)
  })

  it('disabling the sub-toggle clears geometryOverride back to null (without disarming D.7 itself)', async () => {
    await armDropTankFailure()
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    const toggle = w.find('[data-action="toggle-drop-tank-lateral-cg"]')
    // Enable then disable.
    await toggle.trigger('change')
    await w.vm.$nextTick()
    await toggle.trigger('change')
    await w.vm.$nextTick()
    const store = useGncStore()
    // D.7 itself remains armed; only the lateral CG sub-toggle was cleared.
    expect(store.draft.separationFault?.dropTankFailure?.tStartS).toBe(60.0)
    expect(
      store.draft.separationFault?.dropTankFailure?.geometryOverride,
    ).toBeNull()
  })
})
