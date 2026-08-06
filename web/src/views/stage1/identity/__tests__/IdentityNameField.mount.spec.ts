// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// G1 closure (Rule #31 الفِئَة 9 — handler execution proof) for
// IdentityNameField.vue (Page 1.0 vehicle/entry).
//
// Background
// ----------
// The companion `IdentityNameField.spec.ts` (9 source-shape tests)
// locks the *static* contracts: import path, regex absence, comment
// block, `vehicle.update({ name: sanitizeName(value) })` shape. It
// reads the .vue file as text — never executes Vue, never wires the
// @input handler, never sees a runtime exception.
//
// This file closes that gap by mounting the component in jsdom and
// proving each operator-facing handler actually runs without crashing
// AND that the store receives the value the operator typed. It is the
// converse of the founding bug for الفِئَة 9 (Page31Sensors.setMode,
// 2026-05-31): `structuredClone(reactive proxy)` threw `DataCloneError`
// while every source-shape test stayed green and the user was the
// first to discover the dead handler.
//
// Scope (3 tests):
//   1. Typing into the input flows through sanitizeName + lands in
//      vehicle.draft.name (handler executes + store updates).
//   2. wizardSigned injection disables the input (signed-draft guard
//      surfaced in DOM, not just in source).
//   3. Repeated input events do not throw (founding-bug converse:
//      runtime exception would crash the handler before reaching the
//      store).
//
// @req SR-DSN-VEHICLE-SCHEMA-PARITY-001 Rule #31 الفِئَة 9 + Rule #15
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { computed } from 'vue'

import IdentityNameField from '@/views/stage1/identity/IdentityNameField.vue'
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

// Default mount (no signed injection → wizardSigned defaults to false
// via the component's `inject(..., computed(() => false))` fallback).
function mountField(): VueWrapper {
  return mount(IdentityNameField)
}

// Mount with wizardSigned forced to true so we can prove the disabled
// guard surfaces in the DOM. The component's `inject<Ref<boolean>>`
// reads from the wizard layout; we replicate the contract with a
// computed ref so the type matches what the layout provides.
function mountFieldSigned(): VueWrapper {
  const signed = computed(() => true)
  return mount(IdentityNameField, {
    global: {
      provide: {
        wizardSigned: signed,
      },
    },
  })
}

// ---------------------------------------------------------------------------
// Test cases
// ---------------------------------------------------------------------------
describe('IdentityNameField — handler execution proof (G1, Rule #31 الفِئَة 9)', () => {
  it('typing into the input writes the sanitized value to the store', async () => {
    wrapper = mountField()
    const input = wrapper.find<HTMLInputElement>('#vehicle-name')
    expect(input.exists()).toBe(true)

    // Type a name with a hash-poisoning invisible code point (U+200B
    // ZERO WIDTH SPACE) appended. The sanitizer must strip it so the
    // stored name is the visible-only form. This proves the @input
    // handler EXECUTES (not just exists in the source) AND that
    // sanitizeName is wired into the path (not bypassed).
    await input.setValue('Qabthah-2\u200B')

    const vehicle = useVehicleStore()
    // The sanitizer replaces invisible chars with a single space, so
    // the stored value is 'Qabthah-2 ' (trailing space). The trim is
    // the caller's responsibility (deliberate — see sanitizeName.ts
    // doc). Lock the canonical normalized form here.
    expect(vehicle.draft.name).toBe('Qabthah-2 ')
  })

  it('wizardSigned injection disables the input (signed-draft guard surfaces in DOM)', async () => {
    wrapper = mountFieldSigned()
    const input = wrapper.find<HTMLInputElement>('#vehicle-name')
    expect(input.exists()).toBe(true)

    // Vue serialises `:disabled="true"` as the bare HTML attribute.
    // The browser then refuses to fire @input on the disabled control;
    // this is the visible half of the signed-draft guard (the store
    // half is the early-return inside `setName`, locked by the
    // companion spec).
    expect(input.attributes('disabled')).toBeDefined()
  })

  it('repeated input events execute without throwing (founding-bug converse)', async () => {
    // This is the canonical الفِئَة 9 test: prove the handler runs
    // through its whole body on multiple keystrokes. A future
    // refactor that introduces `structuredClone(vehicle.draft)` or
    // dereferences an undefined ref inside setName would throw here
    // — exactly the failure mode that founded Rule #31 الفِئَة 9 in
    // the Page31Sensors.setMode crash (2026-05-31). No try/catch:
    // any exception bubbles into a test failure with the stack.
    wrapper = mountField()
    const input = wrapper.find<HTMLInputElement>('#vehicle-name')
    await input.setValue('a')
    await input.setValue('ab')
    await input.setValue('abc')
    await input.setValue('') // empty also valid (operator clearing)
    await input.setValue('final')

    const vehicle = useVehicleStore()
    expect(vehicle.draft.name).toBe('final')
  })
})
