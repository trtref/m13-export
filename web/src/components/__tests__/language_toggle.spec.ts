/**
 * LanguageToggle — vitest contract tests.
 *
 * Pattern follows `compliance_dashboard.spec.ts` /
 * `ablation_report_panel.spec.ts` — source-text checks because
 * `@vue/test-utils` is not installed and vitest runs in node (no jsdom).
 *
 * Behaviour (click → locale flip → DOM `dir`/`lang` flip) is covered
 * end-to-end by `web/e2e/language_toggle.spec.ts` against a real
 * browser. The vitest layer here locks the *source-level* contracts
 * that any refactor would silently break:
 *
 *   1. The button shows the *target* language as label (Wikipedia /
 *      Google pattern), never the current one.
 *   2. The button uses `t('nav.languageSwitchTo*')` for aria-label —
 *      the strings live in `messages.ts`, not duplicated locally.
 *   3. The button carries the canonical testid `lang-toggle` that the
 *      Playwright e2e keys off.
 *   4. `type="button"` so it never submits a surrounding form.
 *   5. The Languages icon (lucide) is imported, not a flag emoji
 *      (Norman: flags = countries, NOT languages).
 *   6. TopNav imports + renders LanguageToggle in its right cluster.
 *   7. `messages.ts` defines both `nav.languageSwitchToArabic` and
 *      `nav.languageSwitchToEnglish` for *both* locales (EN + AR), so
 *      each operator hears the action announced in their language.
 *
 * @see web/src/components/LanguageToggle.vue
 * @see web/src/i18n/useI18n.ts (locale flip + localStorage persistence)
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

import { MESSAGES } from '@/i18n/messages'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const TOGGLE = resolve(__dirname, '..', 'LanguageToggle.vue')
const TOPNAV = resolve(__dirname, '..', 'TopNav.vue')

function readToggle(): string {
  return readFileSync(TOGGLE, 'utf-8')
}
function readTopNav(): string {
  return readFileSync(TOPNAV, 'utf-8')
}

// ---------------------------------------------------------------------------
// LanguageToggle component contract
// ---------------------------------------------------------------------------

describe('LanguageToggle — source contract', () => {
  it('imports useI18n + t from the shared helper', () => {
    const src = readToggle()
    expect(src).toMatch(/from '@\/i18n\/useI18n'/)
    expect(src).toContain('useI18n')
    expect(src).toContain('setLocale')
  })

  it('imports the Languages icon (no flag emojis)', () => {
    const src = readToggle()
    expect(src).toContain('lucide-vue-next')
    expect(src).toContain('Languages')
    // Norman: flags = countries, NOT languages. 22 Arabic countries,
    // 60+ English. Do not conflate.
    expect(src).not.toMatch(/[🇸🇦🇺🇸🇬🇧🇪🇬🇦🇪]/u)
  })

  it('renders the *target* locale label (Wikipedia pattern)', () => {
    const src = readToggle()
    // Both target labels appear as static literals — when in EN we
    // show "العربية", when in AR we show "English". Each operator
    // sees their own language as the affordance.
    expect(src).toContain("'العربية'")
    expect(src).toContain("'English'")
  })

  it('uses t() for aria-label (no duplicated strings)', () => {
    const src = readToggle()
    expect(src).toContain("t('nav.languageSwitchToArabic')")
    expect(src).toContain("t('nav.languageSwitchToEnglish')")
  })

  it('binds aria-label and title to the same value (a11y + tooltip parity)', () => {
    const src = readToggle()
    expect(src).toMatch(/:aria-label="ariaLabel"/)
    expect(src).toMatch(/:title="ariaLabel"/)
  })

  it('exposes data-testid="lang-toggle" for e2e (matches Playwright default + project convention)', () => {
    const src = readToggle()
    expect(src).toContain('data-testid="lang-toggle"')
  })

  it('uses type="button" so it never submits a surrounding form', () => {
    const src = readToggle()
    expect(src).toContain('type="button"')
  })

  it('binds :lang to the target locale (BCP-47 hint for screen readers)', () => {
    const src = readToggle()
    expect(src).toMatch(/:lang="targetLocale"/)
  })

  it('reaches a 32px+ minimum tap target (Apple HIG / WCAG AA)', () => {
    const src = readToggle()
    // The button has min-h-[32px] + py-1 + a 14px icon + text — the
    // computed hit-box clears the recommended floor. Assert on the
    // utility classes so a future style refactor cannot silently
    // shrink the target.
    expect(src).toMatch(/min-h-\[32px\]/)
  })

  it('marks the icon aria-hidden so the screen reader does not double-read', () => {
    const src = readToggle()
    expect(src).toContain('aria-hidden="true"')
  })
})

// ---------------------------------------------------------------------------
// TopNav wiring contract
// ---------------------------------------------------------------------------

describe('TopNav — LanguageToggle integration', () => {
  it('imports LanguageToggle from the shared components folder', () => {
    const src = readTopNav()
    expect(src).toContain("import LanguageToggle from '@/components/LanguageToggle.vue'")
  })

  it('renders <LanguageToggle /> in the template', () => {
    const src = readTopNav()
    expect(src).toMatch(/<LanguageToggle\s*\/>/)
  })

  it('places the toggle inside the right-cluster (after the pipeline counter, before the user menu)', () => {
    const src = readTopNav()
    // J-I18N.AR-EXPAND (2026-06-05) — the counter was refactored from a
    // literal `{{ deps.approvedCount }}/{{ STAGES.length }}` into a
    // localised `t('nav.pipelineCounter', { done, total })`. The
    // structural contract (toggle lives between counter + user menu)
    // is unchanged; only the anchor string updates.
    const counter = src.indexOf("t('nav.pipelineCounter'")
    const toggle = src.indexOf('<LanguageToggle')
    const userMenuTrigger = src.indexOf("@click.stop=\"toggleMenu\"")
    expect(counter).toBeGreaterThan(0)
    expect(toggle).toBeGreaterThan(counter)
    expect(toggle).toBeLessThan(userMenuTrigger)
  })

  it('renders the toggle outside any v-if="auth.user" guard (visible on /login)', () => {
    const src = readTopNav()
    // The whole right cluster wrapper has no v-if; the user-menu
    // dropdown items individually guard on auth.user, but the
    // toggle is a sibling of that guarded block, not a child.
    // We assert by reading a small window around the toggle and
    // confirming no v-if literal lives in it.
    const idx = src.indexOf('<LanguageToggle')
    const window = src.slice(Math.max(0, idx - 200), idx + 50)
    expect(window).not.toMatch(/v-if="auth\.user"/)
  })
})

// ---------------------------------------------------------------------------
// messages.ts catalogue contract
// ---------------------------------------------------------------------------

describe('messages.ts — language switch labels exist for both locales', () => {
  it('EN catalogue exposes both switch strings', () => {
    const en = MESSAGES.en.nav as Record<string, string>
    expect(en.languageSwitchToArabic).toBe('Switch language to Arabic')
    expect(en.languageSwitchToEnglish).toBe('Switch language to English')
  })

  it('AR catalogue exposes both switch strings', () => {
    const ar = MESSAGES.ar.nav as Record<string, string>
    expect(ar.languageSwitchToArabic).toBe('تبديل اللغة إلى العربية')
    expect(ar.languageSwitchToEnglish).toBe('تبديل اللغة إلى الإنجليزية')
  })

  it('AR strings are non-empty (no fallthrough to EN)', () => {
    const ar = MESSAGES.ar.nav as Record<string, string>
    expect(ar.languageSwitchToArabic.length).toBeGreaterThan(0)
    expect(ar.languageSwitchToEnglish.length).toBeGreaterThan(0)
    // Sanity: AR strings should contain Arabic letters.
    expect(ar.languageSwitchToArabic).toMatch(/[\u0600-\u06FF]/)
    expect(ar.languageSwitchToEnglish).toMatch(/[\u0600-\u06FF]/)
  })
})
