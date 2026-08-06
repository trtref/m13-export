/**
 * E2E — J-LPL Phase 7 VISUAL-PLAYWRIGHT — Cinema launcher parts golden.
 *
 * Closes the deferred half of J-LPL Phase 7 (cinema reach). The STATIC
 * + WIRING halves already landed:
 *
 *   STATIC half (2026-06-21):
 *     `web/src/composers/__tests__/launcher_parts_catalog_integrity.spec.ts`
 *     — every archetype with `hostIdFor !== null` ships a real GLB
 *     under `web/public/data/launchers/hosts/<id>/model.glb` whose
 *     `part.json` validates against `LauncherPartContract`.
 *
 *   WIRING half (J-PMV Phase 5F → J-LPL Phase 7):
 *     `usePreviewCinematicVehicleScene.ts` calls
 *     `enhanceLauncherWithParts(launcherGroup, …, signal)` right
 *     after `buildLauncher(…)` — Stage-4 cinema replay upgrades to
 *     Level-2 launcher GLBs the moment they ship; until then
 *     load-or-fallback returns 0 enhanced parts and the procedural
 *     silhouette is byte-identical (Rule #20).
 *
 * Where the goldens are captured:
 *
 *   We render the launcher at Stage 2.3 (`/stage/mission/launch-setup`)
 *   rather than Stage 4 cinema (`/stage/simulate/cinema`) because the
 *   two share the SAME `buildLauncher` + `applyLauncherParts` /
 *   `enhanceLauncherWithParts` code path — after the J-PMV Phase 5F
 *   composable extraction the build code lives in
 *   `usePreviewCinematicVehicleScene.ts` and is called by both. The
 *   Stage 2.3 path:
 *
 *     a. doesn't require a completed mission + sim run + verdict,
 *     b. uses a fixed camera framing (no rocket-tracking),
 *     c. is reproducible without the WASM engine spin-up cost.
 *
 *   The silhouette + host the cinema renders at t≈0 IS the silhouette
 *   captured here — same composer, same materials, same parts.
 *
 *   The cinema-specific camera and motion blur are unrelated to the
 *   Phase 7 contract (which is "Level-2 launcher visible") — that
 *   contract is the kit-bash silhouette + host pad, period.
 *
 *   Honest scope (Rule #38): this spec does NOT verify the cinema's
 *   rocket-tracking follow camera composes the launcher into the
 *   first frame; that is a separate camera contract (see [[seam-now-
 *   body-later-pattern]] notes in `01_LAUNCHER_PARTS_LIBRARY.md`).
 *
 * Run-only commands:
 *
 *   First commit (capture goldens):
 *     npx playwright test --project=visual-regression \
 *       --update-snapshots launcher_parts_visual-regression
 *
 *   Subsequent runs (verify):
 *     npx playwright test --project=visual-regression \
 *       launcher_parts_visual-regression
 *
 * @req SR-LAUNCH-3D-001 SR-LAUNCH-3D-002 SR-CINEMA-LAUNCHER-001
 */
import { test, expect, type Page } from '@playwright/test'

const DEV_USER = 'operator'
const DEV_PASS = 'operator'
const PAGE_URL = '/stage/mission/launch-setup'

const ARCHETYPES = [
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

async function login(
  page: Page,
  request: Page['request'],
  archetype: Archetype,
  vehicleDraft: Record<string, unknown> | null = null,
): Promise<void> {
  const tokRes = await request.post('http://127.0.0.1:8000/api/auth/login', {
    data: { username: DEV_USER, password: DEV_PASS },
  })
  const tok = (await tokRes.json()).token as string
  await page.addInitScript(({ t, archetype, vehicleDraft }) => {
    try {
      const isAircraftLauncher =
        archetype === 'aircraft_pylon' || archetype === 'aircraft_rail'
      localStorage.setItem('jihad.auth.token.v1', t)
      localStorage.setItem(
        'jihad.simulationScenario.draft.v1',
        JSON.stringify({
          missionType: 'ballistic',
          launchSite: {
            country: 'YE',
            siteName: 'Launcher visual fixture',
            lat_deg: 15.3694,
            lon_deg: 44.191,
            alt_m: 2250,
          },
          // Aircraft launchers are physically valid only in air-launch mode.
          // Seeding them as ground launchers triggers Page 2.3's registry
          // guard and intentionally normalises the choice to free_body.
          launchMode: {
            mode: isAircraftLauncher ? 'air' : 'ground',
            launcher_type: archetype,
          },
          targetType: 'stationary',
          launchSetup: {
            elevation_deg: isAircraftLauncher ? 90 : 8,
            azimuth_deg: 0,
            window_start: null,
            window_end: null,
          },
          visitedPages: ['mission-type', 'launch-site'],
        }),
      )
      if (vehicleDraft !== null) {
        const serialized = JSON.stringify(vehicleDraft)
        localStorage.setItem('jihad.vehicle.draft.v4', serialized)
        localStorage.setItem('jihad.vehicle.draft.v3', serialized)
      } else {
        localStorage.removeItem('jihad.vehicle.draft.v4')
        localStorage.removeItem('jihad.vehicle.draft.v3')
      }
    } catch {
      /* ignore */
    }
  }, { t: tok, archetype, vehicleDraft })
}

// Visual-regression project — one golden per archetype.
test.describe('Cinema launcher parts golden — per archetype', () => {
  test.describe.configure({ mode: 'serial' })

  for (const archetype of ARCHETYPES) {
    test(`${archetype} launcher renders stable procedural inspection`, async ({
      page,
      request,
    }) => {
      await login(page, request, archetype)
      await page.goto(PAGE_URL)

      const surface = page.locator(
        '[data-testid="mission-right-rail-launcher3d"]',
      )
      const composer = surface.locator(
        '[data-testid="launcher-composer-canvas"]',
      )
      await expect(composer).toBeVisible({ timeout: 8_000 })
      await expect(
        surface.locator('[data-testid="launcher-reference-state"]'),
      ).toBeVisible()

      // Wait beyond the delayed-GLB failure window observed by the operator.
      // Unverified axis/mount contracts must remain procedural fallbacks, so
      // no late asset may mutate the coherent first frame.
      await page.waitForTimeout(1_500)

      // Capture only the composer canvas — HUD chrome, hotspots, and
      // the form panel sit OUTSIDE this locator, so the golden tracks
      // ONLY the launcher silhouette + host pad + kit parts.
      await expect(composer).toHaveScreenshot(
        `cinema-launcher-${archetype}.png`,
        {
          // Generous tolerance: the launcher composer uses an
          // orbiting camera that settles to its rest frame in the
          // first ~300 ms; small DPR-rounding shifts move tens of
          // pixels. Tightening this is a Phase 7+ follow-up.
          maxDiffPixelRatio: 0.10,
          animations: 'disabled',
          timeout: 15_000,
        },
      )
    })
  }
})

test('Qabthah1 + Rail stays incompatible, disclosed and pixel-stable', async ({
  page,
  request,
}) => {
  await login(page, request, 'rail', {
    name: 'Qabthah1',
    family: 'single_stage_tactical',
    source: 'clone',
    cloneSource: 'Qabthah1',
    physicsLineage: {
      kind: 'library-clone',
      representativeId: 'Qabthah1',
      recordedAt: '2026-07-13T00:00:00Z',
    },
    frame: { length_m: 2.1, diameter_m: 0.12, wallThicknessMm: 2.0 },
    stages: [],
  })
  await page.goto(PAGE_URL)

  const rail = page.locator('[data-testid="mission-right-rail-launcher3d"]')
  const composer = rail.locator('[data-testid="launcher-composer-canvas"]')
  await expect(composer).toBeVisible({ timeout: 10_000 })
  await expect(rail.locator('[data-testid="launcher-rule18-banner"]')).toBeVisible()
  await expect(rail.locator('[data-testid="launcher-reference-disclosure"]')).toContainText(
    'Reference silhouette',
  )
  const alternatives = rail.locator('[data-testid="launcher-compatible-alternatives"]')
  await expect(alternatives).toContainText('Free body')
  await expect(alternatives).toContainText('Soft launch tube')
  await expect(alternatives).toContainText('Tube')
  await expect(alternatives).not.toContainText('soft_tube')
  await expect(rail.locator('[data-testid="launcher-part-fallback"]')).toBeVisible()

  await page.waitForTimeout(250)
  const earlyCanvas = await composer.screenshot({ animations: 'disabled' })
  await page.waitForTimeout(1_500)
  const settledCanvas = await composer.screenshot({ animations: 'disabled' })
  expect(settledCanvas.equals(earlyCanvas)).toBe(true)
  await expect(
    rail.locator('[data-testid="preview-play-toggle"]'),
  ).toBeDisabled()

  await expect(rail).toHaveScreenshot('qabthah1-incompatible-rail.png', {
    animations: 'disabled',
    maxDiffPixelRatio: 0.04,
    timeout: 15_000,
  })
})
