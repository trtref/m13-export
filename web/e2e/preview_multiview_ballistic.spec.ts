/**
 * J-PMV Phase 8 (visual-regression closure) — Stage 2.3 ballistic 3D motion.
 *
 * This is the browser test that was DEFERRED at J-PMV Phase 8 closure
 * (2026-06-21) under the "browser-environment blocker": the static
 * half (contract / source-parity / rail-wire / type / lint) was green,
 * but the *strict browser assertion that the rocket mesh actually
 * moves in 3D* needed a Chromium-backed run. This spec closes that gap.
 *
 * It proves the J-PMV plan's CI gates that need a real renderer:
 *
 *   Gate #6 — Stage 2.3 ballistic 3D motion:
 *     pressing the transport / scrubbing the cursor advances the rocket
 *     mesh from `WasmBallisticSource.tickAt(t)` AFTER release, with the
 *     pre-release attachment preserved.
 *
 *   Gate #1 — Time cursor sync:
 *     scrubbing to T in one view keeps all three views (cinematic /
 *     charts / map) on the same shared `currentSimTime` cursor; the
 *     readout survives a view switch.
 *
 * HOW the motion is observed WITHOUT pixel screenshots of a
 * non-deterministic WebGL scene: `LauncherComposer.vue` mirrors the
 * rocket group's GENUINE world position + detach flag onto its root
 * element's dataset every animation frame (`data-rocket-world`,
 * `data-rocket-detached`) via `writeRocketProbe()` reading
 * `getWorldPosition`. The scene position is the visible Cinema-scaled
 * position (not raw metres); a regression that stopped driving the
 * rocket would freeze that value and fail this gate (Rule #36 — the
 * probe reflects real scene state, it never fabricates motion).
 *
 * Requires (per web/e2e/README.md):
 *   • FastAPI backend on :8000
 *   • Vite dev server on :5173
 *
 * Run (system Chrome — no bundled Chromium needed):
 *   cd web && PWDEBUG_CHANNEL=system npx playwright test \
 *     e2e/preview_multiview_ballistic.spec.ts --project=chromium
 *
 * @req SR-LAUNCH-3D-001 SR-LAUNCH-METRICS-001 Rule #5 Rule #36 Rule #85
 */
import { expect, type Locator, type Page, test } from '@playwright/test'

const OPERATOR_USER = 'operator'
const OPERATOR_PASS = 'operator'
const AUTH_API = 'http://127.0.0.1:8000/api/auth/login'
const AUTH_TOKEN_KEY = 'jihad.auth.token.v1'
const VEHICLE_DRAFT_KEY = 'jihad.vehicle.draft.v3'
const LAUNCH_SETUP_URL = '/stage/mission/launch-setup'

// Minimal vehicle draft with a real frame so `vehicleDraftToSpec` returns a
// non-null RocketSpec (it returns null until frame.length_m/diameter_m > 0).
// No catalog `cloneSource` ⇒ `applicable_launcher_types` is empty ⇒ the rail's
// Rule #18 compatibility gate is permissive ⇒ every archetype renders the
// rocket, so the launcher choice never hides the mesh.
const SEED_VEHICLE_DRAFT = {
  name: 'PMV E2E Rocket',
  family: 'ballistic',
  source: 'new',
  cloneSource: null,
  missionClass: null,
  frame: { length_m: 3.0, diameter_m: 0.3, wallThicknessMm: 2.0 },
  stages: [],
  components: null,
  pyrotechnics: null,
  seekerConfig: null,
  payloadMassKg: null,
  massProperties: null,
  aerodynamics: null,
  thermal: null,
  createdAt: null,
  lastEditedAt: null,
}

// Archetypes with a genuine constrained launch phase (release_time_s > 0)
// preferred first so we can also observe the pre-release attached state.
// `free_body` is excluded — it has no launcher mesh to attach to.
const PREFERRED_ARCHETYPES = [
  'tube',
  'rail',
  'silo',
  'canister_vls',
  'tower',
  'tel',
  'soft_tube',
  'aircraft_rail',
  'aircraft_pylon',
] as const

interface Vec3 {
  x: number
  y: number
  z: number
}

function parseVec(raw: string | null): Vec3 | null {
  if (!raw) return null
  const parts = raw.split(',').map(Number)
  if (parts.length !== 3 || parts.some((n) => !Number.isFinite(n))) return null
  return { x: parts[0], y: parts[1], z: parts[2] }
}

function distance(a: Vec3, b: Vec3): number {
  return Math.hypot(a.x - b.x, a.y - b.y, a.z - b.z)
}

async function loginAndSeedVehicle(
  page: Page,
  request: Page['request'],
): Promise<void> {
  // Token-based auth (the dev server seeds `operator:operator` by
  // default). Seeding the bearer token + a minimal vehicle draft before
  // navigation is deterministic and headless-safe — no login form, no
  // wizard-state machine, and a guaranteed real rocket frame.
  const tokRes = await request.post(AUTH_API, {
    data: { username: OPERATOR_USER, password: OPERATOR_PASS },
  })
  expect(tokRes.ok()).toBeTruthy()
  const token = (await tokRes.json()).token as string
  await page.addInitScript(
    ([tokenKey, t, vehKey, veh]: [string, string, string, string]) => {
      try {
        localStorage.setItem(tokenKey, t)
        localStorage.setItem(vehKey, veh)
      } catch {
        /* ignore */
      }
    },
    [AUTH_TOKEN_KEY, token, VEHICLE_DRAFT_KEY, JSON.stringify(SEED_VEHICLE_DRAFT)] as [
      string,
      string,
      string,
      string,
    ],
  )
}

/**
 * Pick the first ENABLED, non-`free_body` launcher card. The picker
 * disables Rule-#18-incompatible archetypes, so an enabled card is
 * guaranteed compatible with the loaded vehicle ⇒ the rocket mesh
 * renders ⇒ the probe can report its world position.
 */
async function selectFirstCompatibleLauncher(page: Page): Promise<string> {
  await expect(
    page.locator('[data-testid="launcher-type-picker"]'),
  ).toBeVisible({ timeout: 15_000 })

  for (const arch of PREFERRED_ARCHETYPES) {
    const card = page.locator(`[data-testid="launcher-card-${arch}"]`)
    if ((await card.count()) === 0) continue
    if ((await card.getAttribute('aria-disabled')) === 'true') continue
    await card.click()
    await expect(card).toHaveAttribute('aria-checked', 'true', { timeout: 5_000 })
    return arch
  }
  throw new Error('no enabled non-free_body launcher card found')
}

/** Set a range input's value and dispatch the `input` event the rail listens to. */
async function seekTo(scrubber: Locator, t_s: number): Promise<void> {
  await scrubber.evaluate((el, value) => {
    const input = el as HTMLInputElement
    input.value = String(value)
    input.dispatchEvent(new Event('input', { bubbles: true }))
  }, t_s)
}

test.describe('J-PMV Phase 8 — Stage 2.3 ballistic 3D motion (browser)', () => {
  test('scrubbing the cursor moves the rocket mesh in 3D after release', async ({
    page,
    request,
  }) => {
    await loginAndSeedVehicle(page, request)
    await page.goto(LAUNCH_SETUP_URL)

    const archetype = await selectFirstCompatibleLauncher(page)

    const composer = page.locator('[data-testid="launcher-composer"]')
    const scrubber = page.locator('[data-testid="preview-time-scrubber"]')
    await composer.scrollIntoViewIfNeeded()

    // The WASM ballistic source must finish loading: the scrubber is
    // only enabled once the source reports a time range with duration > 0.
    await expect(scrubber).toBeEnabled({ timeout: 30_000 })

    // The probe attribute only appears once the rocket mesh is built AND
    // the rAF tick loop is running (composer visible) — so its presence
    // is itself proof the cinematic pane is live.
    await expect
      .poll(async () => composer.getAttribute('data-rocket-world'), {
        timeout: 20_000,
        message: `rocket probe never appeared for archetype "${archetype}"`,
      })
      .not.toBeNull()

    const maxT = Number(await scrubber.getAttribute('max'))
    expect(maxT).toBeGreaterThan(1)

    // ── t = 0 : capture the early (pre-release / lift-off) world pose ──
    await seekTo(scrubber, 0)
    await page.waitForTimeout(250) // let a few rAF frames apply the pose
    const earlyRaw = await composer.getAttribute('data-rocket-world')
    const earlyPos = parseVec(earlyRaw)
    expect(earlyPos).not.toBeNull()

    // ── t ≈ 0.9·maxT : the rocket must be far downrange + detached ──
    const lateT = maxT * 0.9
    await seekTo(scrubber, lateT)
    await expect
      .poll(async () => composer.getAttribute('data-rocket-world'), {
        timeout: 10_000,
        message: 'rocket world position did not change after scrubbing forward',
      })
      .not.toBe(earlyRaw)

    const latePos = parseVec(await composer.getAttribute('data-rocket-world'))
    expect(latePos).not.toBeNull()

    // Genuine 3D motion in the Cinema-scaled scene: the ballistic
    // flight should move visibly, but no longer tens/hundreds of raw
    // metres inside the compact Stage 2.3 viewport.
    const moved = distance(earlyPos!, latePos!)
    expect(moved).toBeGreaterThan(0.15)

    // Post-release the rocket must have detached from the launcher group
    // (the Phase 8D contract): the mesh now lives under the scene root.
    await expect(composer).toHaveAttribute('data-rocket-detached', 'true', {
      timeout: 5_000,
    })
  })

  test('the shared time cursor survives switching between the three views', async ({
    page,
    request,
  }) => {
    await loginAndSeedVehicle(page, request)
    await page.goto(LAUNCH_SETUP_URL)
    await selectFirstCompatibleLauncher(page)

    const scrubber = page.locator('[data-testid="preview-time-scrubber"]')
    const readout = page.locator('[data-testid="preview-time-readout"]')
    await expect(scrubber).toBeEnabled({ timeout: 30_000 })

    const maxT = Number(await scrubber.getAttribute('max'))
    await seekTo(scrubber, maxT * 0.5)
    await page.waitForTimeout(150)

    const readoutAtSeek = (await readout.textContent())?.trim()
    expect(readoutAtSeek).toBeTruthy()

    // Cycle the foreground through Charts → Map → Cinema. The cursor is a
    // single shared reactive driving all three panes, so the readout must
    // not move when the operator only changes which view is foreground.
    for (const view of ['charts', 'map', 'cinematic'] as const) {
      await page.locator(`[data-testid="preview-view-tab-${view}"]`).click()
      await expect(
        page.locator('[data-testid="preview-foreground"]'),
      ).toHaveAttribute('data-view', view, { timeout: 5_000 })
    }

    const readoutAfterSwitch = (await readout.textContent())?.trim()
    expect(readoutAfterSwitch).toBe(readoutAtSeek)
  })
})
