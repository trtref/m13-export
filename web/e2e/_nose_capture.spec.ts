/**
 * TEMP — capture the rocket nose render to confirm the reported
 * "inverted/flared head" defect. Not part of the suite; delete after use.
 */
import { test, type Page } from '@playwright/test'

const DEV_USER = 'operator'
const DEV_PASS = 'operator'

async function login(page: Page): Promise<void> {
  await page.goto('/login')
  await page.locator('input[autocomplete="username"]').fill(DEV_USER)
  await page.locator('input[autocomplete="current-password"]').fill(DEV_PASS)
  await page.locator('input[autocomplete="current-password"]').press('Enter')
  await page.waitForURL((u) => !/\/login/.test(u.toString()), { timeout: 15_000 })
}

test('capture nose', async ({ page }) => {
  await page.addInitScript(() => {
    try {
      localStorage.setItem('jihad.vehicle.draft.v3', JSON.stringify({
        name: 'SlenderOgive', family: null, source: 'blank', cloneSource: null,
        missionClass: null,
        frame: { length_m: 2.5, diameter_m: 0.12, finenessRatio: 20.8, wallThicknessMm: 2.0 },
        stages: [{ finConfig: 'X', finLocation: 'tail' }],
        components: null, pyrotechnics: null, seekerConfig: null,
        massProperties: null, aerodynamics: null, thermal: null,
      }))
    } catch { /* ignore */ }
  })

  await login(page)
  await page.goto('/stage/vehicle')
  // Let the route compile + the THREE scene build & settle.
  await page.waitForSelector('canvas', { timeout: 30_000 })
  await page.waitForTimeout(6000)

  await page.screenshot({ path: 'e2e/__nose__/full_page.png', fullPage: false })

  const canvas = page.locator('canvas').first()
  await canvas.screenshot({ path: 'e2e/__nose__/rocket_canvas.png' })

  // Top ~35% of the canvas = nose region.
  const box = await canvas.boundingBox()
  if (box) {
    await page.screenshot({
      path: 'e2e/__nose__/nose_crop.png',
      clip: { x: box.x, y: box.y, width: box.width, height: box.height * 0.4 },
    })
  }
})
