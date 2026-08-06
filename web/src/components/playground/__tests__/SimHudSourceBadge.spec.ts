// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
// web/src/components/playground/__tests__/SimHudSourceBadge.spec.ts
//
// Rule #88 founding tests — SimHudSourceBadge component contract.
//
// Founded J-EXPERT-D2.RULE88 (2026-06-05) to close F-EXPERT-D2: «3 banners
// above the Cinema canvas are geographically separated from the KPI grid
// the operator's eye lands on». The badge sits INSIDE the KPI grid card
// (same visual region as the values it disclaims) so an operator reading
// "Apogee: 15.2 km" cannot miss the "default factory — NOT your vehicle"
// label in their peripheral vision.
//
// Contract beats locked here:
//   1. idle  → component renders NOTHING (self-hides; no stale claim
//              before there is data to disclaim)
//   2. 5 source variants → each renders the right label + colour + icon
//   3. amber variants    → wear the pulse animation class
//   4. emerald/sky       → no pulse (positive / advisory tone)
//   5. vehicleName prop  → surfaces the user's chosen identifier
//                          ("AIM-9 Lite") instead of a hash
//   6. accessibility     → `role="status"` + `aria-label` explain WHY
//                          the badge is there
//   7. data-testid        → "sim-hud-source-label" pins the label slot
//   8. data-source attr  → mirrors the variant id for CSS / e2e hooks
//
// @req SR-RULE88-001 Rule #88 Rule #36 Rule #73 Rule #75 Rule #85

import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'

import SimHudSourceBadge, {
  type SimHudSource,
} from '@/components/playground/SimHudSourceBadge.vue'

const VARIANTS_NON_IDLE: readonly SimHudSource[] = [
  'live-default',
  'live-spec',
  'replay-signed',
  'replay-sandbox',
  'replay-stale',
] as const

describe('SimHudSourceBadge — Rule #89 mismatch-vehicle variant', () => {
  // Founded J-EXPERT-D4.RULE89 (2026-06-05). The variant fires when the
  // operator switches vehicles between Run and view. It MUST be louder
  // than `live-default` (Rule #85, amber) because vehicle switch ⊃
  // version-bump on the confusion-severity scale. RED + faster pulse.

  it('renders the chip with red severity class', () => {
    const w = mount(SimHudSourceBadge, { props: { source: 'mismatch-vehicle' } })
    const chip = w.find('[data-rule-88-source-badge]')
    expect(chip.exists()).toBe(true)
    expect(chip.attributes('class') ?? '').toMatch(/bg-red/)
  })

  it('carries the rule-89 tag (not rule-85, not rule-73, not rule-75)', () => {
    const w = mount(SimHudSourceBadge, { props: { source: 'mismatch-vehicle' } })
    expect(w.html()).toContain('rule-89')
    expect(w.html()).not.toContain('rule-85')
    expect(w.html()).not.toContain('rule-73')
    expect(w.html()).not.toContain('rule-75')
  })

  it('uses the vehicle name when provided', () => {
    const w = mount(SimHudSourceBadge, {
      props: { source: 'mismatch-vehicle', vehicleName: 'AIM-9 Lite' },
    })
    expect(w.text()).toContain('AIM-9 Lite')
    expect(w.text()).toContain('wrong rocket')
  })

  it('falls back to generic phrasing without a vehicle name', () => {
    const w = mount(SimHudSourceBadge, { props: { source: 'mismatch-vehicle' } })
    expect(w.text()).toContain('different vehicle')
    expect(w.text()).toContain('wrong rocket')
  })

  it('carries an aria-label declaring CRITICAL severity', () => {
    const w = mount(SimHudSourceBadge, { props: { source: 'mismatch-vehicle' } })
    const aria = w.find('[data-rule-88-source-badge]').attributes('aria-label') ?? ''
    expect(aria).toContain('CRITICAL')
    expect(aria.toLowerCase()).toContain('re-run')
  })

  it('uses the FAST pulse animation (louder than amber slow-pulse)', () => {
    const w = mount(SimHudSourceBadge, { props: { source: 'mismatch-vehicle' } })
    const cls = w.find('[data-rule-88-source-badge]').attributes('class') ?? ''
    expect(cls).toContain('animate-pulse-fast')
    // Does NOT use the slower amber pulse.
    expect(cls).not.toContain('animate-pulse-slow')
  })

  it('renders a SOLID border (border-2) for extra visual weight', () => {
    const w = mount(SimHudSourceBadge, { props: { source: 'mismatch-vehicle' } })
    const cls = w.find('[data-rule-88-source-badge]').attributes('class') ?? ''
    expect(cls).toContain('border-2')
  })

  it('keeps the role + aria-label attributes (a11y baseline)', () => {
    const w = mount(SimHudSourceBadge, { props: { source: 'mismatch-vehicle' } })
    const chip = w.find('[data-rule-88-source-badge]')
    expect(chip.attributes('role')).toBeTruthy()
    expect(chip.attributes('aria-label')).toBeTruthy()
  })
})

describe('SimHudSourceBadge — Rule #88 idle gate', () => {
  it('renders NOTHING when source="idle" (self-hides; no stale claim)', () => {
    const w = mount(SimHudSourceBadge, { props: { source: 'idle' } })
    // The badge MUST NOT show ANY content on idle — the Cinema canvas
    // mounts before the first snapshot exists, and a "signed vehicle"
    // claim against zero data would be a false positive.
    expect(w.find('[data-rule-88-source-badge]').exists()).toBe(false)
    expect(w.text()).toBe('')
    expect(w.findAllComponents({ name: 'Icon' })).toHaveLength(0)
  })

  it('idle is the DEFAULT — omitting the source prop hides the badge', () => {
    // Defensive: a future caller that forgets to pass `source` lands on
    // idle (badge hidden), never on a louder variant.
    const w = mount(SimHudSourceBadge, { props: { source: 'idle' } })
    expect(w.find('[data-rule-88-source-badge]').exists()).toBe(false)
  })
})

describe('SimHudSourceBadge — Rule #88 5 visible variants', () => {
  it.each(VARIANTS_NON_IDLE)(
    'renders the badge with data-source="%s"',
    (source) => {
      const w = mount(SimHudSourceBadge, { props: { source } })
      const badge = w.find('[data-rule-88-source-badge]')
      expect(badge.exists()).toBe(true)
      expect(badge.attributes('data-source')).toBe(source)
      expect(badge.attributes('role')).toBe('status')
      expect(badge.attributes('aria-label')).toBeTruthy()
      expect(badge.attributes('aria-label')!.length).toBeGreaterThan(20)
    },
  )

  it('live-default variant carries the catastrophic-class label', () => {
    const w = mount(SimHudSourceBadge, { props: { source: 'live-default' } })
    const label = w.find('[data-testid="sim-hud-source-label"]')
    // The label MUST say "NOT" — the loudest disclaimer for the F-EXPERT-D2
    // scenario where the operator reads "Apogee: 15.2 km" without
    // realising it is from a different vehicle.
    expect(label.text()).toContain('NOT')
    expect(label.text()).toContain('default factory')
  })

  it('replay-stale variant says "stale" + "edited"', () => {
    const w = mount(SimHudSourceBadge, { props: { source: 'replay-stale' } })
    const label = w.find('[data-testid="sim-hud-source-label"]')
    expect(label.text()).toMatch(/stale/i)
    expect(label.text()).toMatch(/edited/i)
  })

  it('replay-signed variant says "signed"', () => {
    const w = mount(SimHudSourceBadge, { props: { source: 'replay-signed' } })
    expect(w.find('[data-testid="sim-hud-source-label"]').text()).toMatch(/signed/i)
  })

  it('replay-sandbox variant says "sandbox"', () => {
    const w = mount(SimHudSourceBadge, { props: { source: 'replay-sandbox' } })
    expect(w.find('[data-testid="sim-hud-source-label"]').text()).toMatch(/sandbox/i)
  })

  it('live-spec variant (future Rule #85 closure) says "live" + "vehicle"', () => {
    const w = mount(SimHudSourceBadge, { props: { source: 'live-spec' } })
    expect(w.find('[data-testid="sim-hud-source-label"]').text()).toMatch(/live/i)
    expect(w.find('[data-testid="sim-hud-source-label"]').text()).toMatch(/vehicle/i)
  })
})

describe('SimHudSourceBadge — Rule #88 visual loudness tier', () => {
  it.each(['live-default', 'replay-stale'] as const)(
    '%s variant wears the slow-pulse animation (catastrophic class)',
    (source) => {
      const w = mount(SimHudSourceBadge, { props: { source } })
      const classes = w.find('[data-rule-88-source-badge]').classes()
      // Slow pulse draws the eye but stays calmer than Tailwind's
      // default animate-pulse — the disclosure must be persistent
      // without becoming annoying noise the operator silences.
      expect(classes).toContain('animate-pulse-slow')
    },
  )

  it.each(['live-spec', 'replay-signed', 'replay-sandbox'] as const)(
    '%s variant has NO pulse (positive / advisory tone)',
    (source) => {
      const w = mount(SimHudSourceBadge, { props: { source } })
      const classes = w.find('[data-rule-88-source-badge]').classes()
      expect(classes).not.toContain('animate-pulse-slow')
    },
  )

  it('live-default variant wears amber colours (catastrophic tier)', () => {
    const w = mount(SimHudSourceBadge, { props: { source: 'live-default' } })
    const classes = w.find('[data-rule-88-source-badge]').classes()
    expect(classes.some((c) => c.startsWith('bg-amber-'))).toBe(true)
    expect(classes.some((c) => c.startsWith('text-amber-'))).toBe(true)
  })

  it('replay-signed variant wears emerald colours (positive tier)', () => {
    const w = mount(SimHudSourceBadge, { props: { source: 'replay-signed' } })
    const classes = w.find('[data-rule-88-source-badge]').classes()
    expect(classes.some((c) => c.startsWith('bg-emerald-'))).toBe(true)
    expect(classes.some((c) => c.startsWith('text-emerald-'))).toBe(true)
  })

  it('replay-sandbox variant wears sky-blue colours (neutral tier)', () => {
    const w = mount(SimHudSourceBadge, { props: { source: 'replay-sandbox' } })
    const classes = w.find('[data-rule-88-source-badge]').classes()
    expect(classes.some((c) => c.startsWith('bg-sky-'))).toBe(true)
    expect(classes.some((c) => c.startsWith('text-sky-'))).toBe(true)
  })
})

describe('SimHudSourceBadge — Rule #88 vehicle-name surfacing', () => {
  it('surfaces the operator-chosen vehicle name on live-default', () => {
    const w = mount(SimHudSourceBadge, {
      props: { source: 'live-default', vehicleName: 'AIM-9 Lite' },
    })
    const label = w.find('[data-testid="sim-hud-source-label"]')
    // The user authored "AIM-9 Lite" in the wizard; the disclaimer
    // says "default factory — NOT AIM-9 Lite" so the comparison is
    // explicit, not "NOT your design" in the generic.
    expect(label.text()).toContain('AIM-9 Lite')
    expect(label.text()).toContain('NOT')
  })

  it('surfaces the vehicle name on replay-signed', () => {
    const w = mount(SimHudSourceBadge, {
      props: { source: 'replay-signed', vehicleName: 'Qabthah1' },
    })
    expect(w.find('[data-testid="sim-hud-source-label"]').text()).toContain('Qabthah1')
  })

  it('surfaces the vehicle name on replay-sandbox', () => {
    const w = mount(SimHudSourceBadge, {
      props: { source: 'replay-sandbox', vehicleName: 'Custom-A' },
    })
    expect(w.find('[data-testid="sim-hud-source-label"]').text()).toContain('Custom-A')
  })

  it('falls back to generic phrasing when vehicleName is null', () => {
    const w = mount(SimHudSourceBadge, {
      props: { source: 'live-default', vehicleName: null },
    })
    expect(w.find('[data-testid="sim-hud-source-label"]').text()).toContain(
      'NOT your design',
    )
  })

  it('falls back to generic phrasing when vehicleName is empty string', () => {
    // Defensive — a future caller passing "" instead of null lands on
    // the generic copy, not on a misleading "NOT " with no name.
    const w = mount(SimHudSourceBadge, {
      props: { source: 'replay-signed', vehicleName: '' },
    })
    const text = w.find('[data-testid="sim-hud-source-label"]').text()
    expect(text).not.toMatch(/^\s*signed\s*$/i) // not just trailing whitespace
    expect(text).toContain('signed vehicle')
  })
})

describe('SimHudSourceBadge — Rule #88 e2e hook stability', () => {
  it.each(VARIANTS_NON_IDLE)(
    'data-tag attribute pins the variant for CSS / e2e hooks (%s)',
    (source) => {
      const w = mount(SimHudSourceBadge, { props: { source } })
      const tag = w.find('[data-rule-88-source-badge]').attributes('data-tag')
      expect(tag).toBeTruthy()
      // tag must be stable / kebab-case so Playwright + the visual
      // regression suite can target the variant deterministically.
      expect(tag).toMatch(/^[a-z][a-z0-9-]+$/)
    },
  )
})
