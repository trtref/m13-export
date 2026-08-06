// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/gnc/__tests__/GncFaultInjectionPanel.staged_honesty.spec.ts
//
// Runtime-reach honesty regression: faults that have an execution consumer
// must never retain the obsolete "staged / not physics" badge.

import { mount } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { beforeEach, describe, expect, it } from 'vitest'

import GncFaultInjectionPanel from '../GncFaultInjectionPanel.vue'

beforeEach(() => {
  setActivePinia(createPinia())
  if (typeof localStorage !== 'undefined') localStorage.clear()
})

async function open(w: ReturnType<typeof mount>): Promise<void> {
  const root = w.find('details[data-state="root"]')
  if (root.exists()) {
    ;(root.element as HTMLDetailsElement).open = true
    await w.vm.$nextTick()
  }
}

const BADGE = '[data-state="staged-not-physics-badge"]'

describe('GncFaultInjectionPanel — runtime reach honesty', () => {
  it('does not falsely label the runtime-integrated comms / power / environment groups as staged', async () => {
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    for (const group of ['comms', 'power', 'environment']) {
      expect(
        w.find(`[data-fault-group="${group}"] ${BADGE}`).exists(),
        `${group} group must not carry the obsolete staged badge`,
      ).toBe(false)
    }
  })

  it('shows no staged badge when nothing is armed', async () => {
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    expect(w.findAll(BADGE).length).toBe(0)
  })

  it('keeps thrust_asymmetry labelled as live physics after it is armed', async () => {
    const w = mount(GncFaultInjectionPanel)
    await open(w)
    expect(w.findAll(BADGE).length).toBe(0)
    await w.find('[data-field="thrust-asymmetry-enable"]').setValue(true)
    expect(w.findAll(BADGE).length).toBe(0)
  })
})
