/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// A18 follow-up (2026-06-02) — Rule #31 cat 7 / WCAG 2.1 SC 4.1.2 regression
// guard for `GraphicsSettingsPanel.vue`.
//
// Pre-fix, the Quality preset picker rendered four `<button>`s with
// `aria-pressed` (toggle-button pattern) inside a `<fieldset>`+`<legend>`.
// They were mutually-exclusive presets — semantically a RADIO GROUP — so
// assistive tech announced four independent toggle buttons instead of "one
// of four". The Environment selector was already a native `<input type=
// "radio">` group inside a `<fieldset>`+`<legend>`, which is WCAG-compliant
// on its own.
//
// Post-fix, the Quality container is a `role="radiogroup"` named by the
// existing visible `<legend>` (`aria-labelledby="gfx-quality-legend"`), each
// preset is `role="radio"` with `aria-checked`, and clicking a preset is
// the documented handler-execution proof (Rule #31 cat 9) that drives the
// shared `useGraphicsSettings` singleton. The Environment block is left
// alone — native radios + fieldset is the canonical pattern.
//
// Mirrors the active wizard selector contract (Rule #23 reuse).
//
// @req SR-UX-052  Rule #31 cat 7 a11y picker pattern
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'

import GraphicsSettingsPanel from '@/components/graphics/GraphicsSettingsPanel.vue'
import { useGraphicsSettings } from '@/composables/useGraphicsSettings'

let wrapper: VueWrapper | null = null

beforeEach(() => {
  try {
    localStorage.clear()
  } catch {
    /* jsdom noop */
  }
  // The composable holds a module-level singleton ref; reset to a known
  // baseline so tests do not bleed quality state across cases.
  useGraphicsSettings().setQuality('medium')
})

afterEach(() => {
  if (wrapper) {
    wrapper.unmount()
    wrapper = null
  }
})

function mountPanel(): VueWrapper {
  return mount(GraphicsSettingsPanel)
}

async function flush(w: VueWrapper) {
  await w.vm.$nextTick()
  await w.vm.$nextTick()
}

describe('GraphicsSettingsPanel — Quality picker a11y (Rule #31 cat 7)', () => {
  it('Quality container is role=radiogroup named by the visible legend', async () => {
    wrapper = mountPanel()
    await flush(wrapper)
    const group = wrapper.find('[data-testid="gfx-quality-radiogroup"]')
    expect(group.exists()).toBe(true)
    expect(group.attributes('role')).toBe('radiogroup')
    // aria-labelledby points at the existing visible <legend>, so SR
    // announces "Quality" when entering the group.
    expect(group.attributes('aria-labelledby')).toBe('gfx-quality-legend')
    const legend = wrapper.find('#gfx-quality-legend')
    expect(legend.exists()).toBe(true)
    expect(legend.text()).toContain('Quality')
  })

  it('renders exactly four role=radio presets (ultra / high / medium / low)', async () => {
    wrapper = mountPanel()
    await flush(wrapper)
    const radios = wrapper
      .find('[data-testid="gfx-quality-radiogroup"]')
      .findAll('[role="radio"]')
    expect(radios.length).toBe(4)
    const labels = radios.map((r) => r.text())
    expect(labels).toEqual(['Ultra', 'High', 'Medium', 'Low'])
    // Per-preset data-testids are stable hooks for future Playwright sweeps.
    expect(wrapper.find('[data-testid="gfx-quality-ultra"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="gfx-quality-high"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="gfx-quality-medium"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="gfx-quality-low"]').exists()).toBe(true)
  })

  it('marks exactly one role=radio aria-checked=true at any time (the active preset)', async () => {
    wrapper = mountPanel()
    await flush(wrapper)
    const checked = wrapper
      .find('[data-testid="gfx-quality-radiogroup"]')
      .findAll('[role="radio"]')
      .filter((r) => r.attributes('aria-checked') === 'true')
    expect(checked.length).toBe(1)
    expect(checked[0].text()).toBe('Medium')
  })

  it('the legacy aria-pressed attribute is gone (replaced by aria-checked)', async () => {
    wrapper = mountPanel()
    await flush(wrapper)
    // aria-pressed belongs to toggle BUTTONS, not radios. Locking it out
    // here makes a future regression (someone re-introducing the toggle
    // pattern) fail loud instead of drifting back to the pre-fix state.
    const stillPressed = wrapper
      .find('[data-testid="gfx-quality-radiogroup"]')
      .findAll('[aria-pressed]')
    expect(stillPressed.length).toBe(0)
  })

  it('handler-execution proof: clicking a preset moves aria-checked + mutates the singleton', async () => {
    wrapper = mountPanel()
    await flush(wrapper)
    const settings = useGraphicsSettings()
    expect(settings.quality.value).toBe('medium')

    const high = wrapper.find('[data-testid="gfx-quality-high"]')
    await high.trigger('click')
    await flush(wrapper)

    expect(settings.quality.value).toBe('high')
    expect(high.attributes('aria-checked')).toBe('true')

    const medium = wrapper.find('[data-testid="gfx-quality-medium"]')
    expect(medium.attributes('aria-checked')).toBe('false')
  })

  it('the Environment fieldset still uses native radios (already WCAG-compliant)', async () => {
    wrapper = mountPanel()
    await flush(wrapper)
    // Native <input type=radio name=gfx-env> inside a <fieldset>+<legend> is
    // the canonical pattern — we do NOT wrap it in role="radiogroup" again
    // (would be redundant). This locks the discipline: only the Quality
    // BUTTON list grew a radiogroup role; the native radios stayed native.
    const envRadios = wrapper.findAll('input[type="radio"][name="gfx-env"]')
    expect(envRadios.length).toBeGreaterThan(0)
  })
})
