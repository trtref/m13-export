// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.PAGE10.GAP2 (2026-06-03) — SaveStatusBanner mount tests.
//
// Background
// ----------
// The Rule #31 deep inspection of `vehicle/entry` (2026-06-03) flagged
// two Rule #13 fail-loud visibility gaps in the silent save path:
//   1. `serverState='offline'` produced NO visible UI signal (the
//      `reportError` toast suppresses network errors by design, so
//      the operator could edit for an hour, lose wifi, and only
//      discover on reload that nothing reached the backend).
//   2. `serverState='error'` surfaced a toast (auto-dismiss 8s) but
//      left no persistent affordance to retry — once the toast faded,
//      the operator was back to silence.
//
// `SaveStatusBanner.vue` closes both gaps with a single read-only
// surface mounted at the wizard layout level. These tests lock the
// 5 contracts that matter operationally:
//
//   1. Hidden on the happy path (`synced`, `creating`, `syncing`,
//      `idle`, `signed`) — operators on a healthy connection see
//      nothing.
//   2. Renders the amber `offline` variant with the correct copy +
//      icon (CloudOff).
//   3. Renders the red `error` variant with `lastError` detail +
//      icon (AlertCircle).
//   4. Retry button fires the injected callback exactly once per
//      click + is disabled while `retrying=true`.
//   5. A11y contract — `role="status"` + `aria-live="polite"` +
//      retry button `aria-label` names the state for screen readers.
//
// Why component-level mount (not integration through the wizard layout):
// the layout already has its own integration test surface
// (`VehicleWizardLayout` mount specs); duplicating the banner contract
// at both layers would mean a future refactor (e.g. moving the banner
// to mission/gnc wizards in their own GAP2 follow-ups) drags
// regressions across N test files. Component-level mount keeps the
// banner contract LOCAL to the banner so the consumer wizards are free
// to evolve.
//
// @req SR-DSN-VEHICLE-FAIL-LOUD-002 Rule #13 + Rule #23 + Rule #31 category 6
import { afterEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'

import SaveStatusBanner from '@/components/wizard/SaveStatusBanner.vue'
import type { VehicleServerState } from '@/stores/useVehicleStore'

let wrapper: VueWrapper | null = null

afterEach(() => {
  if (wrapper) {
    wrapper.unmount()
    wrapper = null
  }
})

interface MountOpts {
  serverState: VehicleServerState
  lastError?: string | null
  retrying?: boolean
  onRetry?: () => void
}

function mountBanner(opts: MountOpts): VueWrapper {
  return mount(SaveStatusBanner, {
    props: {
      serverState: opts.serverState,
      lastError: opts.lastError ?? null,
      retrying: opts.retrying ?? false,
      onRetry: opts.onRetry ?? (() => {}),
    },
  })
}

describe('SaveStatusBanner — visibility gating (Rule #31 category 6)', () => {
  // The 5 happy-path states must produce ZERO DOM output. The wizard
  // layout already renders the `signed` banner separately; this banner
  // is exclusively for `offline + error`.
  const HAPPY_PATH_STATES: VehicleServerState[] = [
    'idle',
    'creating',
    'syncing',
    'synced',
    'signed',
  ]

  for (const state of HAPPY_PATH_STATES) {
    it(`hides the banner when serverState='${state}' (happy path stays clean)`, () => {
      wrapper = mountBanner({ serverState: state })
      // The root element is v-if'd off the visible computed — no DOM
      // node should render at all (not even an empty span). The
      // mount wrapper's `html()` returns the root template comment
      // marker that Vue inserts for v-if, but the `data-testid`
      // selector confirms the actual banner is gone.
      expect(wrapper.find('[data-testid="save-status-banner"]').exists()).toBe(false)
    })
  }
})

describe('SaveStatusBanner — offline variant (Rule #13 fail-loud for transient network failures)', () => {
  it('renders the amber CloudOff banner with the canonical offline copy', () => {
    wrapper = mountBanner({ serverState: 'offline' })
    const banner = wrapper.find('[data-testid="save-status-banner"]')
    expect(banner.exists()).toBe(true)
    expect(banner.attributes('data-state')).toBe('offline')

    // Tailwind palette assertion — amber = `warning` (yellow in
    // the JIHAD tailwind config, NOT red `danger`). A future palette
    // refactor swapping warning→danger would silently change the
    // semantic signal; lock the class so the swap requires intent.
    const cls = banner.classes().join(' ')
    expect(cls).toMatch(/border-warning/)
    expect(cls).toMatch(/bg-warning/)
    expect(cls).toMatch(/text-warning/)

    // Canonical copy — locks the operator-visible message to the
    // exact phrasing. If a localisation refactor renames "Working
    // offline" or removes "saved locally", the test fails so the
    // change is intentional, not accidental.
    const title = wrapper.find('[data-testid="save-status-title"]').text()
    expect(title).toContain('Working offline')
    expect(title).toContain('saved locally')
    expect(title).toContain('sync when reconnected')
  })

  it('omits the detail line when lastError is null (no noise on the offline path)', () => {
    wrapper = mountBanner({ serverState: 'offline', lastError: null })
    expect(wrapper.find('[data-testid="save-status-detail"]').exists()).toBe(false)
  })
})

describe('SaveStatusBanner — error variant (Rule #13 fail-loud for server rejections)', () => {
  it('renders the red AlertCircle banner with lastError detail', () => {
    wrapper = mountBanner({
      serverState: 'error',
      lastError: 'frame.lengthM must be > 0',
    })
    const banner = wrapper.find('[data-testid="save-status-banner"]')
    expect(banner.exists()).toBe(true)
    expect(banner.attributes('data-state')).toBe('error')

    // Tailwind palette assertion — red = `danger` (eb5757 in the
    // JIHAD config). Locks the semantic contract that error ≠
    // warning visually (the operator's eye must distinguish the two
    // at a glance).
    const cls = banner.classes().join(' ')
    expect(cls).toMatch(/border-danger/)
    expect(cls).toMatch(/bg-danger/)
    expect(cls).toMatch(/text-danger/)

    expect(wrapper.find('[data-testid="save-status-title"]').text()).toContain(
      'rejected by the server',
    )
    expect(wrapper.find('[data-testid="save-status-detail"]').text()).toContain(
      'frame.lengthM must be > 0',
    )
  })

  it('truncates very long lastError strings to keep the banner readable on narrow viewports', () => {
    // The toast carries the full string; the banner is the
    // persistent at-a-glance signal. The 160-char cap keeps the
    // retry button visible on a 720px viewport.
    const longError = 'x'.repeat(500)
    wrapper = mountBanner({ serverState: 'error', lastError: longError })
    const detail = wrapper.find('[data-testid="save-status-detail"]').text()
    expect(detail.length).toBeLessThanOrEqual(160)
    expect(detail.endsWith('…')).toBe(true)
  })

  it('omits the detail line when lastError is null even in error state (defensive)', () => {
    // Defensive case: a 4xx with no axios detail (e.g. server crashed
    // mid-response) leaves `lastError=null`. The title still names
    // the error state; the detail line is just absent.
    wrapper = mountBanner({ serverState: 'error', lastError: null })
    expect(wrapper.find('[data-testid="save-status-title"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="save-status-detail"]').exists()).toBe(false)
  })
})

describe('SaveStatusBanner — retry button (operator-initiated recovery, Rule #15)', () => {
  it('fires the onRetry callback exactly once per click in offline state', async () => {
    const onRetry = vi.fn()
    wrapper = mountBanner({ serverState: 'offline', onRetry })

    const btn = wrapper.find('[data-testid="save-status-retry"]')
    expect(btn.exists()).toBe(true)
    expect(btn.attributes('aria-label')).toBe('Retry save (offline)')

    await btn.trigger('click')
    expect(onRetry).toHaveBeenCalledTimes(1)
  })

  it('fires the onRetry callback in error state with the correct aria-label', async () => {
    const onRetry = vi.fn()
    wrapper = mountBanner({ serverState: 'error', onRetry })

    const btn = wrapper.find('[data-testid="save-status-retry"]')
    expect(btn.attributes('aria-label')).toBe('Retry save (error)')

    await btn.trigger('click')
    expect(onRetry).toHaveBeenCalledTimes(1)
  })

  it('disables the retry button when retrying=true (prevents double-clicks queueing PATCHes)', async () => {
    const onRetry = vi.fn()
    wrapper = mountBanner({
      serverState: 'offline',
      retrying: true,
      onRetry,
    })

    const btn = wrapper.find('[data-testid="save-status-retry"]')
    expect(btn.attributes('disabled')).toBeDefined()
    // The label flips to "Retrying…" so the operator knows the
    // previous click was registered.
    expect(btn.text()).toContain('Retrying…')

    // Click anyway — handler is gated by canRetry. Vue Test Utils
    // dispatches the event even on disabled buttons (browser-like
    // behaviour for keyboard-triggered submits), so we MUST gate in
    // the handler itself (defence in depth).
    await btn.trigger('click')
    expect(onRetry).not.toHaveBeenCalled()
  })
})

describe('SaveStatusBanner — a11y contract', () => {
  it('renders role="status" + aria-live="polite" on the banner root', () => {
    wrapper = mountBanner({ serverState: 'offline' })
    const banner = wrapper.find('[data-testid="save-status-banner"]')
    expect(banner.attributes('role')).toBe('status')
    expect(banner.attributes('aria-live')).toBe('polite')
  })

  it('marks decorative icons as aria-hidden so screen readers skip them', () => {
    wrapper = mountBanner({ serverState: 'error', lastError: 'x' })
    // The state icon (CloudOff / AlertCircle) and the spinner /
    // RotateCw inside the retry button are decorative — the
    // semantic content is in the title + retry aria-label.
    const ariaHiddenSvgs = wrapper.findAll('[aria-hidden="true"]')
    expect(ariaHiddenSvgs.length).toBeGreaterThanOrEqual(2)
  })
})
