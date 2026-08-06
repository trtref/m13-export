// @vitest-environment jsdom
/**
 * Mount tests for <VisualPhysicsDecouplingBanner> (Rule #85 closure,
 * J-R7.RULE85.INFRA.1 2026-06-05).
 *
 * Pins the advisory-banner contract used by the Cinema Live mode +
 * any future visual-physics-decoupled surface:
 *   * `active=false` → no banner mounts (Replay mode in Cinema)
 *   * `active=true`  → banner mounts + carries the canonical
 *     `data-rule-85-banner` attribute (the CI gate's grep contract)
 *     + names the mesh source + the physics source + the remediation
 *     + the MOCK_DEBT tracker id
 *   * Prop overrides land verbatim — the operator's surface-specific
 *     phrasing reaches the rendered banner
 *
 * @req SR-RULE85-001 Rule #85 — Visual-Physics Identity Coupling
 */
import { afterEach, describe, expect, it } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'

import VisualPhysicsDecouplingBanner from '../VisualPhysicsDecouplingBanner.vue'

let wrapper: VueWrapper | null = null

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
})

describe('<VisualPhysicsDecouplingBanner> — Rule #85 closure', () => {
  it('renders nothing when active=false (Replay mode path)', () => {
    wrapper = mount(VisualPhysicsDecouplingBanner, {
      props: { active: false },
    })
    expect(
      wrapper.find('[data-testid="visual-physics-decoupling-banner"]').exists(),
    ).toBe(false)
    // The canonical CI-gate attribute must also be absent.
    expect(wrapper.html()).not.toContain('data-rule-85-banner')
  })

  it('renders the canonical banner when active=true', () => {
    wrapper = mount(VisualPhysicsDecouplingBanner, {
      props: { active: true },
    })
    const banner = wrapper.find(
      '[data-testid="visual-physics-decoupling-banner"]',
    )
    expect(banner.exists()).toBe(true)
    // The Rule #85 CI-gate attribute MUST be present so
    // `tools/check_visual_physics_identity.py` can grep it.
    expect(wrapper.html()).toContain('data-rule-85-banner')
  })

  it('emits the rule-85 label + ADVISORY tag when active', () => {
    wrapper = mount(VisualPhysicsDecouplingBanner, {
      props: { active: true },
    })
    const banner = wrapper.find(
      '[data-testid="visual-physics-decoupling-banner"]',
    )
    expect(banner.text()).toMatch(/rule-85/i)
    expect(banner.text()).toMatch(/ADVISORY/)
  })

  it('renders default mesh + physics + remediation copy when no props passed', () => {
    wrapper = mount(VisualPhysicsDecouplingBanner, {
      props: { active: true },
    })
    expect(
      wrapper.find('[data-testid="visual-physics-decoupling-mesh"]').text(),
    ).toContain('authored vehicle')
    expect(
      wrapper.find('[data-testid="visual-physics-decoupling-physics"]').text(),
    ).toContain('Default factory')
    expect(
      wrapper
        .find('[data-testid="visual-physics-decoupling-remediation"]')
        .text(),
    ).toContain('Replay mode')
  })

  it('honours surface-specific prop overrides', () => {
    wrapper = mount(VisualPhysicsDecouplingBanner, {
      props: {
        active: true,
        meshSource: 'Custom mesh source label',
        physicsSource: 'Custom physics source label',
        remediation: 'Custom remediation instruction',
        trackerId: 'custom-mock-debt-id',
      },
    })
    expect(
      wrapper.find('[data-testid="visual-physics-decoupling-mesh"]').text(),
    ).toBe('Custom mesh source label')
    expect(
      wrapper.find('[data-testid="visual-physics-decoupling-physics"]').text(),
    ).toBe('Custom physics source label')
    expect(
      wrapper
        .find('[data-testid="visual-physics-decoupling-remediation"]')
        .text(),
    ).toBe('Custom remediation instruction')
    // The tracker id must appear inline so the operator (or auditor)
    // can grep the MOCK_DEBT registry for the closure session.
    expect(wrapper.text()).toContain('custom-mock-debt-id')
  })

  it('surfaces the canonical default tracker id when none provided', () => {
    wrapper = mount(VisualPhysicsDecouplingBanner, {
      props: { active: true },
    })
    // The Cinema Live mode MOCK_DEBT id is the canonical default per
    // the founding session (J-R7.RULE85.INFRA.1).
    expect(wrapper.text()).toContain('cinema-live-default-factory-physics')
  })

  it('renders accessible role + aria-label so screen readers announce it', () => {
    wrapper = mount(VisualPhysicsDecouplingBanner, {
      props: { active: true },
    })
    const banner = wrapper.find(
      '[data-testid="visual-physics-decoupling-banner"]',
    )
    expect(banner.attributes('role')).toBe('region')
    expect(banner.attributes('aria-label')).toContain('Rule 85')
  })
})

// ---------------------------------------------------------------------------
// J-CINEMA.1.1-AERO-C — `variant` prop disambiguates 3 decoupling states.
// ---------------------------------------------------------------------------

describe('<VisualPhysicsDecouplingBanner> — variant prop (J-CINEMA.1.1-AERO-C)', () => {
  it('defaults to variant="decoupled" when not specified (backward compat)', () => {
    wrapper = mount(VisualPhysicsDecouplingBanner, {
      props: { active: true },
    })
    const banner = wrapper.find(
      '[data-testid="visual-physics-decoupling-banner"]',
    )
    expect(banner.attributes('data-variant')).toBe('decoupled')
    // The default banner text is the J-R7.RULE85.INFRA.1 founding copy.
    expect(
      wrapper.find('[data-testid="visual-physics-decoupling-physics"]').text(),
    ).toContain('Default factory')
    expect(wrapper.text()).toContain('cinema-live-default-factory-physics')
  })

  it('variant="scalars_only" surfaces the AERO-C unsaved-draft messaging', () => {
    wrapper = mount(VisualPhysicsDecouplingBanner, {
      props: { active: true, variant: 'scalars_only' },
    })
    const banner = wrapper.find(
      '[data-testid="visual-physics-decoupling-banner"]',
    )
    expect(banner.attributes('data-variant')).toBe('scalars_only')

    // Headline calls out that the aero is the approximation, not the
    // whole vehicle identity (different from the 'decoupled' headline).
    expect(
      wrapper.find('[data-testid="visual-physics-decoupling-message"]').text(),
    ).toContain('Aero is approximate')

    // Physics-source explanation names which fields ARE live (mass + thrust
    // + burn) vs which are synthetic (drag + normal force + inertia).
    const physicsText = wrapper.find(
      '[data-testid="visual-physics-decoupling-physics"]',
    ).text()
    expect(physicsText).toContain('mass + thrust + burn')
    expect(physicsText).toContain('synthetic')

    // Remediation tells the operator to save the vehicle (Option C path).
    expect(
      wrapper.find('[data-testid="visual-physics-decoupling-remediation"]').text(),
    ).toContain('Save the vehicle')

    // Tracker id flips to the AERO-C debt entry.
    expect(wrapper.text()).toContain('cinema-live-aero-from-default-factory-synthetic')
  })

  it('variant="aero_fetch_failed" surfaces the server-error remediation', () => {
    wrapper = mount(VisualPhysicsDecouplingBanner, {
      props: { active: true, variant: 'aero_fetch_failed' },
    })
    const banner = wrapper.find(
      '[data-testid="visual-physics-decoupling-banner"]',
    )
    expect(banner.attributes('data-variant')).toBe('aero_fetch_failed')

    // Severity escalates from ADVISORY to WARNING for this variant —
    // distinguishes "expected fallback" (scalars_only) from "something
    // went wrong" (server returned 404/422/503).
    expect(
      wrapper.find('[data-testid="visual-physics-decoupling-severity"]').text(),
    ).toBe('WARNING')

    // Headline names the catalog-aero fetch failure explicitly.
    expect(
      wrapper.find('[data-testid="visual-physics-decoupling-message"]').text(),
    ).toContain('Catalog aero unavailable')

    // Remediation references console diagnostics (operator can grep
    // axios's structured detail) + suggests Replay mode.
    expect(
      wrapper.find('[data-testid="visual-physics-decoupling-physics"]').text(),
    ).toContain('Catalog aero fetch failed')
    expect(
      wrapper.find('[data-testid="visual-physics-decoupling-remediation"]').text(),
    ).toContain('Retry')
  })

  it('honours surface-specific prop overrides across all variants', () => {
    wrapper = mount(VisualPhysicsDecouplingBanner, {
      props: {
        active: true,
        variant: 'scalars_only',
        meshSource: 'Custom mesh source',
        physicsSource: 'Custom physics source',
        remediation: 'Custom remediation',
        trackerId: 'custom-tracker',
      },
    })
    // Explicit prop wins over the variant's default copy.
    expect(
      wrapper.find('[data-testid="visual-physics-decoupling-mesh"]').text(),
    ).toBe('Custom mesh source')
    expect(
      wrapper.find('[data-testid="visual-physics-decoupling-physics"]').text(),
    ).toBe('Custom physics source')
    expect(
      wrapper.find('[data-testid="visual-physics-decoupling-remediation"]').text(),
    ).toBe('Custom remediation')
    expect(wrapper.text()).toContain('custom-tracker')
  })

  it('hides for every variant when active=false', () => {
    for (const variant of ['decoupled', 'scalars_only', 'aero_fetch_failed'] as const) {
      const w = mount(VisualPhysicsDecouplingBanner, {
        props: { active: false, variant },
      })
      expect(
        w.find('[data-testid="visual-physics-decoupling-banner"]').exists(),
      ).toBe(false)
      w.unmount()
    }
  })
})
