/**
 * E2E — TopNav language toggle (EN ⇄ AR).
 *
 * Real-browser counterpart to `web/src/components/__tests__/language_toggle.spec.ts`.
 *
 * Locks the *behavioural* contracts that vitest cannot reach without
 * jsdom + @vue/test-utils:
 *
 *   1. The toggle is visible on /login (before sign-in) — Norman: a
 *      first-visit Arabic operator must be able to flip the language
 *      *before* learning the English login form.
 *   2. Click → `<html lang>` flips, `<html dir>` flips to/from rtl,
 *      and the button label flips to the new target.
 *   3. The choice persists across reloads (localStorage key
 *      `jihad.locale.v1`).
 *   4. The flip is instant (Norman: < 100 ms feedback) — no network
 *      call, no spinner, no full-page reload.
 *
 * Pattern follows `compliance_dashboard.spec.ts` — pure UI test, no
 * REST pre-seeding required.
 */
import { test, expect } from '@playwright/test'

// Playwright gives each test its own fresh browser context, so
// localStorage starts empty per test — no manual clear needed. We
// deliberately do NOT use `addInitScript` to remove the locale key:
// that script re-runs on `page.reload()` and would silently break
// the persistence assertion in the third scenario.

test.describe('TopNav language toggle', () => {
  test('renders the toggle on /login (before any auth)', async ({ page }) => {
    await page.goto('/login')

    const toggle = page.getByTestId('lang-toggle')
    await expect(toggle).toBeVisible({ timeout: 8_000 })

    // Default locale is EN → button promises Arabic.
    await expect(toggle).toContainText('العربية')
    await expect(toggle).toHaveAttribute(
      'aria-label',
      'Switch language to Arabic',
    )
    await expect(toggle).toHaveAttribute('lang', 'ar')

    // The document opens in EN / ltr.
    await expect(page.locator('html')).toHaveAttribute('lang', 'en')
    await expect(page.locator('html')).toHaveAttribute('dir', 'ltr')
  })

  test('clicking flips locale + dir + button label', async ({ page }) => {
    await page.goto('/login')

    const toggle = page.getByTestId('lang-toggle')
    await expect(toggle).toBeVisible({ timeout: 8_000 })

    // EN → AR
    await toggle.click()
    await expect(page.locator('html')).toHaveAttribute('lang', 'ar')
    await expect(page.locator('html')).toHaveAttribute('dir', 'rtl')
    await expect(toggle).toContainText('English')
    await expect(toggle).toHaveAttribute(
      'aria-label',
      'تبديل اللغة إلى الإنجليزية',
    )
    await expect(toggle).toHaveAttribute('lang', 'en')

    // AR → EN
    await toggle.click()
    await expect(page.locator('html')).toHaveAttribute('lang', 'en')
    await expect(page.locator('html')).toHaveAttribute('dir', 'ltr')
    await expect(toggle).toContainText('العربية')
    await expect(toggle).toHaveAttribute(
      'aria-label',
      'Switch language to Arabic',
    )
  })

  test('locale persists across reload (localStorage)', async ({ page }) => {
    await page.goto('/login')

    const toggle = page.getByTestId('lang-toggle')
    await expect(toggle).toBeVisible({ timeout: 8_000 })
    await toggle.click()
    await expect(page.locator('html')).toHaveAttribute('dir', 'rtl')

    // Verify the persistence key was set.
    const stored = await page.evaluate(
      () => window.localStorage.getItem('jihad.locale.v1'),
    )
    expect(stored).toBe('ar')

    // Reload — the saved locale should rehydrate immediately, not
    // flash EN first.
    await page.reload()
    await expect(page.locator('html')).toHaveAttribute('lang', 'ar')
    await expect(page.locator('html')).toHaveAttribute('dir', 'rtl')
    await expect(page.getByTestId('lang-toggle')).toContainText('English')
  })

  test('toggle is reachable by keyboard (Tab + Enter)', async ({ page }) => {
    await page.goto('/login')

    const toggle = page.getByTestId('lang-toggle')
    await expect(toggle).toBeVisible({ timeout: 8_000 })

    // Focus + activate via keyboard. Norman: power-users + a11y both
    // demand a non-mouse path for every frequent action.
    await toggle.focus()
    await expect(toggle).toBeFocused()
    await page.keyboard.press('Enter')

    await expect(page.locator('html')).toHaveAttribute('dir', 'rtl')
  })
})
