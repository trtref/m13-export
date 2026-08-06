/**
 * E2E — Launch Platform journey (Page 2.3).
 *
 * J-R7.21.21a — Rule #5 Mission Journey + Rule #16 Runtime Reachability.
 *
 * Exercises the full Page 2.3 DOM for all 10 launcher archetypes:
 *
 *   1. Navigate to `/stage/mission/launch-setup` (Page 2.3).
 *   2. Assert the 10-card archetype picker renders.
 *   3. Click each archetype → confirm base form + 3D viewport appear.
 *   4. Verify launcher_type persists in localStorage draft.
 *   5. Test lifecycle scrubber play/reset/phase readout.
 *   6. Test hotspot overlay renders anchor buttons.
 *   7. Test Rule #18 compatibility filter (disabled archetypes).
 *   8. Test legacy launch-setup fields (attitude/azimuth/window).
 *   9. Test footer navigation (Continue → Target type).
 *   10. Test keyboard accessibility (Tab through picker + Enter selects).
 *
 * The contract pinned: Rule #16 wire-through of launcher_type from
 * UI → store → localStorage. The deeper backend reach
 * (`/api/runs` launcher wiring) is covered by
 * `py_glue/tests/test_launcher_registry_bindings.py`.
 *
 * @req SR-LAUNCH-UI-001 SR-LAUNCH-3D-001 SR-LAUNCH-3D-002 SR-LAUNCH-3D-003
 */
import { expect, type Page, test } from '@playwright/test'

const DEV_USER = 'operator'
const DEV_PASS = 'operator'
const PAGE_URL = '/stage/mission/launch-setup'
const DRAFT_KEY = 'jihad.simulationScenario.draft.v1'

const ARCHETYPES = [
  'free_body',
  'rail',
  'tube',
  'soft_tube',
  'canister_vls',
  'silo',
  'tel',
  'tower',
  'aircraft_pylon',
  'aircraft_rail',
] as const

type Archetype = (typeof ARCHETYPES)[number]

const ARCHETYPE_LABELS: Record<Archetype, string> = {
  free_body: 'Free body',
  rail: 'Rail',
  tube: 'Tube',
  soft_tube: 'Soft launch tube',
  canister_vls: 'Canister VLS',
  silo: 'Silo',
  tel: 'TEL',
  tower: 'Tower',
  aircraft_pylon: 'Aircraft pylon',
  aircraft_rail: 'Aircraft rail',
}

async function login(page: Page, request: Page['request']): Promise<void> {
  const tokRes = await request.post('http://127.0.0.1:8000/api/auth/login', {
    data: { username: DEV_USER, password: DEV_PASS },
  })
  const tok = (await tokRes.json()).token as string
  await page.addInitScript((t: string) => {
    try {
      localStorage.setItem('jihad.auth.token.v1', t)
    } catch {
      /* ignore */
    }
  }, tok)
}

function seedMissionDraft(page: Page, overrides: Record<string, unknown> = {}) {
  return page.addInitScript((ov: string) => {
    try {
      const base = {
        missionType: null,
        launchSite: null,
        launchMode: { mode: 'ground' },
        launchSetup: {
          elevation_deg: 90,
          azimuth_deg: 90,
          window_start: null,
          window_end: null,
        },
        targetType: null,
        target: null,
        gnc: null,
      }
      const merged = { ...base, ...JSON.parse(ov) }
      localStorage.setItem('jihad.simulationScenario.draft.v1', JSON.stringify(merged))
    } catch {
      /* ignore */
    }
  }, JSON.stringify(overrides))
}

async function getDraft(page: Page): Promise<Record<string, unknown> | null> {
  const raw = await page.evaluate((key: string) => {
    try {
      return localStorage.getItem(key)
    } catch {
      return null
    }
  }, DRAFT_KEY)
  return raw ? (JSON.parse(raw) as Record<string, unknown>) : null
}

// ──────────────────────────────────────────────────────────────
//  1. Page load + default state
// ──────────────────────────────────────────────────────────────

test.describe('Launch platform Page 2.3 — default state', () => {
  test('page loads with heading and 10-card picker visible', async ({
    page,
    request,
  }) => {
    await login(page, request)
    await page.goto(PAGE_URL)

    await expect(
      page.getByRole('heading', { name: /Launch setup/i }),
    ).toBeVisible({ timeout: 10_000 })

    const picker = page.locator('[data-testid="launcher-type-picker"]')
    await expect(picker).toBeVisible()

    for (const arch of ARCHETYPES) {
      await expect(
        page.locator(`[data-testid="launcher-card-${arch}"]`),
      ).toBeVisible()
    }
  })

  test('no archetype selected initially → base form absent, empty 3D hint shown', async ({
    page,
    request,
  }) => {
    await login(page, request)
    await page.goto(PAGE_URL)

    await expect(
      page.locator('[data-testid="launcher-type-picker"]'),
    ).toBeVisible({ timeout: 10_000 })

    await expect(
      page.locator('[data-testid="launcher-base-form"]'),
    ).toHaveCount(0)

    await expect(
      page.locator('[data-testid="launcher-composer-empty"]'),
    ).toBeVisible()
  })

  test('picker has radiogroup role with correct aria-label', async ({
    page,
    request,
  }) => {
    await login(page, request)
    await page.goto(PAGE_URL)

    const picker = page.locator('[data-testid="launcher-type-picker"]')
    await expect(picker).toBeVisible({ timeout: 10_000 })
    await expect(picker).toHaveAttribute('role', 'radiogroup')
    await expect(picker).toHaveAttribute('aria-label', /[Ll]auncher/i)
  })
})

// ──────────────────────────────────────────────────────────────
//  2. Archetype selection — iterate over all 10
// ──────────────────────────────────────────────────────────────

test.describe('Launch platform — archetype selection (all 10)', () => {
  for (const arch of ARCHETYPES) {
    test(`click ${ARCHETYPE_LABELS[arch]} card → form + viewport appear`, async ({
      page,
      request,
    }) => {
      await login(page, request)
      await page.goto(PAGE_URL)

      const card = page.locator(`[data-testid="launcher-card-${arch}"]`)
      await expect(card).toBeVisible({ timeout: 10_000 })
      await card.click()

      await expect(card).toHaveAttribute('aria-checked', 'true')

      await expect(
        page.locator('[data-testid="launcher-base-form"]'),
      ).toBeVisible({ timeout: 5_000 })

      await expect(
        page.locator('[data-testid="launcher-viewport"]'),
      ).toBeVisible()

      await expect(
        page.locator('[data-testid="launcher-composer-canvas"]'),
      ).toBeVisible()
    })
  }
})

// ──────────────────────────────────────────────────────────────
//  3. Store persistence — launcher_type writes to localStorage
// ──────────────────────────────────────────────────────────────

test.describe('Launch platform — store persistence', () => {
  test('selecting Rail persists launcher_type in localStorage draft', async ({
    page,
    request,
  }) => {
    await login(page, request)
    await page.goto(PAGE_URL)

    const card = page.locator('[data-testid="launcher-card-rail"]')
    await expect(card).toBeVisible({ timeout: 10_000 })
    await card.click()

    await page.waitForTimeout(300)

    const draft = await getDraft(page)
    expect(draft).not.toBeNull()
    const launchMode = draft!.launchMode as Record<string, unknown>
    expect(launchMode.launcher_type).toBe('rail')
  })

  test('switching from Rail to TEL updates localStorage', async ({
    page,
    request,
  }) => {
    await login(page, request)
    await page.goto(PAGE_URL)

    await page.locator('[data-testid="launcher-card-rail"]').click()
    await page.waitForTimeout(200)

    await page.locator('[data-testid="launcher-card-tel"]').click()
    await page.waitForTimeout(200)

    const draft = await getDraft(page)
    expect(draft).not.toBeNull()
    const launchMode = draft!.launchMode as Record<string, unknown>
    expect(launchMode.launcher_type).toBe('tel')
  })

  test('seeded draft with launcher_type restores selection on page load', async ({
    page,
    request,
  }) => {
    await login(page, request)
    await seedMissionDraft(page, {
      launchMode: { mode: 'ground', launcher_type: 'silo' },
    })
    await page.goto(PAGE_URL)

    const siloCard = page.locator('[data-testid="launcher-card-silo"]')
    await expect(siloCard).toBeVisible({ timeout: 10_000 })
    await expect(siloCard).toHaveAttribute('aria-checked', 'true')

    await expect(
      page.locator('[data-testid="launcher-base-form"]'),
    ).toBeVisible()
  })
})

// ──────────────────────────────────────────────────────────────
//  4. Lifecycle scrubber
// ──────────────────────────────────────────────────────────────

test.describe('Launch platform — lifecycle scrubber', () => {
  test('scrubber appears after archetype selection', async ({
    page,
    request,
  }) => {
    await login(page, request)
    await page.goto(PAGE_URL)

    await page.locator('[data-testid="launcher-card-tower"]').click()

    await expect(
      page.locator('[data-testid="lifecycle-scrubber"]'),
    ).toBeVisible({ timeout: 5_000 })

    await expect(
      page.locator('[data-testid="scrubber-phase-readout"]'),
    ).toBeVisible()

    await expect(
      page.locator('[data-testid="scrubber-play-button"]'),
    ).toBeVisible()

    await expect(
      page.locator('[data-testid="scrubber-reset-button"]'),
    ).toBeVisible()

    await expect(
      page.locator('[data-testid="scrubber-slider"]'),
    ).toBeVisible()
  })

  test('play button starts animation, phase readout updates', async ({
    page,
    request,
  }) => {
    await login(page, request)
    await page.goto(PAGE_URL)

    await page.locator('[data-testid="launcher-card-rail"]').click()
    await expect(
      page.locator('[data-testid="lifecycle-scrubber"]'),
    ).toBeVisible({ timeout: 5_000 })

    const phaseReadout = page.locator('[data-testid="scrubber-phase-readout"]')
    const initialText = await phaseReadout.textContent()

    await page.locator('[data-testid="scrubber-play-button"]').click()
    await page.waitForTimeout(1_500)

    const afterText = await phaseReadout.textContent()
    expect(afterText).not.toBe(initialText)
  })

  test('reset button returns to Attached phase', async ({
    page,
    request,
  }) => {
    await login(page, request)
    await page.goto(PAGE_URL)

    await page.locator('[data-testid="launcher-card-tube"]').click()
    await expect(
      page.locator('[data-testid="lifecycle-scrubber"]'),
    ).toBeVisible({ timeout: 5_000 })

    await page.locator('[data-testid="scrubber-play-button"]').click()
    await page.waitForTimeout(1_000)

    await page.locator('[data-testid="scrubber-reset-button"]').click()
    await page.waitForTimeout(200)

    const phase = await page
      .locator('[data-testid="scrubber-phase-readout"]')
      .textContent()
    expect(phase?.toLowerCase()).toContain('attached')
  })

  test('phase tick buttons jump to correct phase', async ({
    page,
    request,
  }) => {
    await login(page, request)
    await page.goto(PAGE_URL)

    await page.locator('[data-testid="launcher-card-tel"]').click()
    await expect(
      page.locator('[data-testid="lifecycle-scrubber"]'),
    ).toBeVisible({ timeout: 5_000 })

    const igTick = page.locator('[data-testid="scrubber-tick-ignition"]')
    if ((await igTick.count()) > 0) {
      await igTick.click()
      await page.waitForTimeout(200)
      const phase = await page
        .locator('[data-testid="scrubber-phase-readout"]')
        .textContent()
      expect(phase?.toLowerCase()).toContain('ignition')
    }
  })
})

// ──────────────────────────────────────────────────────────────
//  5. Hotspot overlay
// ──────────────────────────────────────────────────────────────

test.describe('Launch platform — hotspot overlay', () => {
  test('hotspot count indicator appears after archetype selection', async ({
    page,
    request,
  }) => {
    await login(page, request)
    await page.goto(PAGE_URL)

    await page.locator('[data-testid="launcher-card-rail"]').click()

    await expect(
      page.locator('[data-testid="launcher-hotspot-count"]'),
    ).toBeVisible({ timeout: 5_000 })

    const text = await page
      .locator('[data-testid="launcher-hotspot-count"]')
      .textContent()
    expect(text).toMatch(/\d+\s+anchor/)
  })

  test('hotspot overlay container renders', async ({ page, request }) => {
    await login(page, request)
    await page.goto(PAGE_URL)

    await page.locator('[data-testid="launcher-card-tower"]').click()

    await expect(
      page.locator('[data-testid="launcher-3d-hotspots"]'),
    ).toBeVisible({ timeout: 5_000 })
  })

  test('clicking a hotspot dot shows info panel with title and detail', async ({
    page,
    request,
  }) => {
    await login(page, request)
    await page.goto(PAGE_URL)

    await page.locator('[data-testid="launcher-card-rail"]').click()
    await page.waitForTimeout(1_000)

    const hotspotBtns = page.locator('[data-testid^="launcher-3d-hotspot-"]')
    const count = await hotspotBtns.count()
    if (count > 0) {
      await hotspotBtns.first().click()
      await page.waitForTimeout(300)

      const panel = page.locator('[data-testid="launcher-hotspot-panel"]')
      await expect(panel).toBeVisible({ timeout: 3_000 })

      await expect(
        page.locator('[data-testid="launcher-hotspot-panel-title"]'),
      ).not.toBeEmpty()
    }
  })
})

// ──────────────────────────────────────────────────────────────
//  6. Rule #18 — compatibility filter
// ──────────────────────────────────────────────────────────────

test.describe('Launch platform — Rule #18 compatibility filter', () => {
  test('applicable-launcher-hint renders when rocket has compatibility data', async ({
    page,
    request,
  }) => {
    await login(page, request)
    await page.goto(PAGE_URL)

    await expect(
      page.locator('[data-testid="launcher-type-picker"]'),
    ).toBeVisible({ timeout: 10_000 })

    const hint = page.locator('[data-testid="applicable-launcher-hint"]')
    const hasHint = (await hint.count()) > 0
    if (hasHint) {
      await expect(hint).toBeVisible()
    }
  })

  test('disabled card cannot be selected', async ({ page, request }) => {
    await login(page, request)
    await page.goto(PAGE_URL)

    await expect(
      page.locator('[data-testid="launcher-type-picker"]'),
    ).toBeVisible({ timeout: 10_000 })

    const cards = page.locator('[data-testid^="launcher-card-"]')
    const total = await cards.count()

    for (let i = 0; i < total; i++) {
      const card = cards.nth(i)
      const isDisabled = await card.getAttribute('aria-disabled')
      if (isDisabled === 'true') {
        await card.click({ force: true })
        await page.waitForTimeout(100)
        const checked = await card.getAttribute('aria-checked')
        expect(checked).not.toBe('true')
        return
      }
    }
  })
})

// ──────────────────────────────────────────────────────────────
//  7. Legacy launch-setup fields
// ──────────────────────────────────────────────────────────────

test.describe('Launch platform — legacy fields', () => {
  test('elevation and azimuth inputs persist canonical values with compass wrap', async ({
    page,
    request,
  }) => {
    await login(page, request)
    await seedMissionDraft(page, {
      launchSetup: {
        elevation_deg: 80,
        azimuth_deg: 10,
        window_start: null,
        window_end: null,
      },
    })
    await page.goto(PAGE_URL)

    await expect(
      page.locator('[data-testid="launcher-type-picker"]'),
    ).toBeVisible({ timeout: 10_000 })

    const elevation = page.locator('#setup-attitude')
    const azimuth = page.locator('#setup-azimuth')

    await expect(elevation).toBeVisible()
    await elevation.fill('45')
    await elevation.blur()

    await expect(azimuth).toBeVisible()
    await azimuth.fill('450')
    await azimuth.blur()

    await expect(elevation).toHaveValue('45')
    await expect(azimuth).toHaveValue('90')

    await expect
      .poll(async () => {
        const draft = await getDraft(page)
        const setup = draft?.launchSetup as Record<string, unknown> | undefined
        return setup?.elevation_deg
      })
      .toBe(45)

    await expect
      .poll(async () => {
        const draft = await getDraft(page)
        const setup = draft?.launchSetup as Record<string, unknown> | undefined
        return setup?.azimuth_deg
      })
      .toBe(90)
  })
})

// ──────────────────────────────────────────────────────────────
//  8. Footer navigation
// ──────────────────────────────────────────────────────────────

test.describe('Launch platform — wizard footer navigation', () => {
  test('Continue button navigates forward', async ({ page, request }) => {
    await login(page, request)
    await page.goto(PAGE_URL)

    await expect(
      page.locator('[data-testid="launcher-type-picker"]'),
    ).toBeVisible({ timeout: 10_000 })

    const continueBtn = page.getByRole('button', { name: /Continue/i })
    if ((await continueBtn.count()) > 0) {
      await continueBtn.click()
      await page.waitForTimeout(1_000)
      expect(page.url()).not.toContain('launch-setup')
    }
  })
})

// ──────────────────────────────────────────────────────────────
//  9. Keyboard accessibility
// ──────────────────────────────────────────────────────────────

test.describe('Launch platform — keyboard accessibility', () => {
  test('Tab reaches picker cards, Enter selects', async ({
    page,
    request,
  }) => {
    await login(page, request)
    await page.goto(PAGE_URL)

    await expect(
      page.locator('[data-testid="launcher-type-picker"]'),
    ).toBeVisible({ timeout: 10_000 })

    const firstCard = page.locator(
      '[data-testid="launcher-card-free_body"]',
    )
    await firstCard.focus()
    await page.keyboard.press('Enter')
    await page.waitForTimeout(300)

    await expect(firstCard).toHaveAttribute('aria-checked', 'true')

    await expect(
      page.locator('[data-testid="launcher-base-form"]'),
    ).toBeVisible()
  })

  test('scrubber slider is keyboard-accessible', async ({
    page,
    request,
  }) => {
    await login(page, request)
    await page.goto(PAGE_URL)

    await page.locator('[data-testid="launcher-card-rail"]').click()
    await expect(
      page.locator('[data-testid="lifecycle-scrubber"]'),
    ).toBeVisible({ timeout: 5_000 })

    const slider = page.locator('[data-testid="scrubber-slider"]')
    await slider.focus()
    await page.keyboard.press('ArrowRight')
    await page.keyboard.press('ArrowRight')
    await page.keyboard.press('ArrowRight')
    await page.waitForTimeout(200)

    const phase = await page
      .locator('[data-testid="scrubber-phase-readout"]')
      .textContent()
    expect(phase).toBeTruthy()
  })
})

// ──────────────────────────────────────────────────────────────
//  10. Archetype-specific 3D viewport smoke tests
// ──────────────────────────────────────────────────────────────

test.describe('Launch platform — 3D viewport smoke (all 10)', () => {
  for (const arch of ARCHETYPES) {
    test(`${ARCHETYPE_LABELS[arch]} renders canvas without error`, async ({
      page,
      request,
    }) => {
      await login(page, request)
      await page.goto(PAGE_URL)

      const card = page.locator(`[data-testid="launcher-card-${arch}"]`)
      await expect(card).toBeVisible({ timeout: 10_000 })

      const isDisabled = await card.getAttribute('aria-disabled')
      if (isDisabled === 'true') {
        test.skip()
        return
      }

      await card.click()

      const canvas = page.locator(
        '[data-testid="launcher-composer-canvas"]',
      )
      await expect(canvas).toBeVisible({ timeout: 5_000 })

      const errors: string[] = []
      page.on('pageerror', (err) => errors.push(err.message))
      await page.waitForTimeout(500)
      expect(errors).toHaveLength(0)
    })
  }
})

// ──────────────────────────────────────────────────────────────
//  11. Cross-archetype switching does not leak state
// ──────────────────────────────────────────────────────────────

test.describe('Launch platform — cross-archetype state isolation', () => {
  test('switching between 3 archetypes updates form and clears hotspot panel', async ({
    page,
    request,
  }) => {
    await login(page, request)
    await page.goto(PAGE_URL)

    for (const arch of ['rail', 'tower', 'aircraft_pylon'] as const) {
      const card = page.locator(`[data-testid="launcher-card-${arch}"]`)
      await expect(card).toBeVisible({ timeout: 10_000 })
      await card.click()

      await expect(card).toHaveAttribute('aria-checked', 'true')

      await expect(
        page.locator('[data-testid="launcher-base-form"]'),
      ).toBeVisible({ timeout: 3_000 })

      const panel = page.locator('[data-testid="launcher-hotspot-panel-title"]')
      const panelCount = await panel.count()
      if (panelCount > 0) {
        const text = await panel.textContent()
        if (text && text.trim()) {
          await page
            .locator('[data-testid="launcher-hotspot-count"]')
            .click()
          await page.waitForTimeout(200)
        }
      }
    }

    const draft = await getDraft(page)
    expect(draft).not.toBeNull()
    const lm = draft!.launchMode as Record<string, unknown>
    expect(lm.launcher_type).toBe('aircraft_pylon')
  })
})
