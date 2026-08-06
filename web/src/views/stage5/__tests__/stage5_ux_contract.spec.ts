import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { beforeEach, describe, expect, it } from 'vitest'
import { useI18n } from '@/i18n/useI18n'
import { suiteStatusPresentation } from '@/lib/verify-presentation'
import { VERIFY_PAGES } from '@/types/verify'

const here = dirname(fileURLToPath(import.meta.url))
const WEB_ROOT = resolve(here, '..', '..', '..', '..')
const readSrc = (rel: string) => readFileSync(resolve(WEB_ROOT, rel), 'utf8')

describe('Stage 5 operator UX contract', () => {
  beforeEach(() => useI18n().setLocale('ar'))

  it('resolves sanitizer Arabic metadata through explicit keys', () => {
    const sanitizer = VERIFY_PAGES.find((page) => page.slug === 'sanitizer')
    expect(sanitizer?.titleKey).toBe('stage5.pages.sanitizer.title')
    expect(sanitizer?.hintKey).toBe('stage5.pages.sanitizer.hint')
    expect(useI18n().t(sanitizer!.titleKey)).toBe('فاحص الذاكرة والخيوط')
    expect(useI18n().t(sanitizer!.hintKey)).not.toContain('stage5.pages')
  })

  it('keeps Fleet as the explicit 5.0 prerequisite in one canonical sequence', () => {
    expect(VERIFY_PAGES.map(({ slug, number }) => `${number}:${slug}`)).toEqual([
      '5.0:fleet',
      '5.1:property',
      '5.2:differential',
      '5.3:sentinel',
      '5.4:sanitizer',
      '5.5:review',
    ])
    const nav = readSrc('src/components/wizard/VerifyWizardNav.vue')
    const router = readSrc('src/router/index.ts')
    expect(nav).toContain('v-for="meta in VERIFY_PAGES"')
    expect(nav).not.toContain('verify-nav-fleet')
    expect(router).toContain('if (p.slug === "fleet")')
    expect(router).toContain('redirect: { name: "stage.verify.fleet" }')
    expect(router).not.toContain('redirect: { name: "stage.verify.property" }')
    expect(router).not.toMatch(/\.\.\.verifyWizardChildren,[\s\S]{0,500}name:\s*["']stage\.verify\.fleet["']/)
  })

  it('localizes page names inside the shared previous/next controls', () => {
    const footer = readSrc('src/components/wizard/WizardFooter.vue')
    expect(footer).toContain('titleKey?: string')
    expect(footer).toContain('return page.titleKey ? t(page.titleKey) : page.title')
    expect(footer).toContain('next: pageTitle(next)')
  })

  it('distinguishes all six statuses, especially SKIP and ERROR', () => {
    const states = ['idle', 'running', 'pass', 'fail', 'skip', 'error'] as const
    const presented = Object.fromEntries(states.map((state) => [state, suiteStatusPresentation(state)]))
    expect(presented.skip.tone).toBe('warning')
    expect(presented.error.tone).toBe('danger')
    expect(presented.skip.label).not.toBe(presented.idle.label)
    expect(presented.error.label).not.toBe(presented.idle.label)
    const review = readSrc('src/views/stage5/Page55Review.vue')
    expect(review).toContain('data-testid="verify-aggregate-status"')
    expect(review).toContain('suiteStatusPresentation(status)')
  })

  it('explains browsing versus authority beside navigation in both locales', () => {
    const nav = readSrc('src/components/wizard/VerifyWizardNav.vue')
    expect(nav).toContain('data-testid="navigation-authority-explainer"')
    expect(nav).toContain("t('stage5.navigationAuthorityShort')")
    expect(nav).toContain('<details class="group sm:hidden">')
    expect(useI18n().t('stage5.navigationAuthority')).toContain('لا يمنح الاعتماد')
    expect(useI18n().t('stage5.navigationAuthorityShort')).toBe('التصفّح لا يمنح الاعتماد.')
    useI18n().setLocale('en')
    expect(useI18n().t('stage5.navigationAuthority')).toContain('Navigation does not grant approval')
    expect(useI18n().t('stage5.navigationAuthorityShort')).toBe('Browsing is not approval.')
  })

  it('localizes every compact Verify pill in Arabic and English', () => {
    const keys = VERIFY_PAGES.map((page) => page.titleKey.replace(/\.title$/u, '.shortLabel'))
    const arabic = keys.map((key) => useI18n().t(key))
    expect(arabic).toEqual(['الأسطول', 'الثوابت', 'التكافؤ', 'الحارس', 'الفاحص', 'المراجعة', 'القَفل'])
    expect(arabic).not.toEqual(VERIFY_PAGES.map((page) => page.shortLabel))
    useI18n().setLocale('en')
    expect(keys.map((key) => useI18n().t(key))).toEqual([
      'Fleet', 'Invariants', 'Runtime', 'Sentinel', 'Sanitizer', 'Review', 'Lock',
    ])
  })

  it('renders Verify as the same sticky horizontal page row used by Vehicle and Mission', () => {
    const nav = readSrc('src/components/wizard/VerifyWizardNav.vue')
    const layout = readSrc('src/views/stage5/VerifyWizardLayout.vue')
    expect(nav).toContain("orientation?: 'vertical' | 'horizontal'")
    expect(nav).toContain("{ orientation: 'vertical' }")
    expect(nav).toContain("props.orientation === 'horizontal'")
    expect(nav).toContain('aria-orientation="horizontal"')
    expect(nav).toContain('overflow-x-auto')
    expect(nav).toContain('data-testid="verify-nav-overflow-cue"')
    expect(nav).toContain('end-0')
    expect(nav).toContain('rtl:bg-gradient-to-r')
    expect(nav).toContain(':title="pageTooltip(meta)"')
    expect(nav).toContain('{{ pageShortLabel(meta) }}')
    expect(nav).toContain(':aria-current="currentSlug === meta.slug ? \'page\' : undefined"')
    expect(nav).toContain(':data-status="pageStatus(meta) ?? \'idle\'"')
    expect(layout).toContain('sticky top-16')
    expect(layout).toContain('<VerifyWizardNav orientation="horizontal" />')
    expect(layout).not.toContain('lg:col-span-3')
  })

  it('is decision-first and keeps canonical JSON behind deliberate disclosure', () => {
    const review = readSrc('src/views/stage5/Page55Review.vue')
    expect(review.indexOf('data-testid="verify-readiness-summary"')).toBeLessThan(
      review.indexOf('data-testid="verify-run-setup"'),
    )
    expect(review).toContain('data-testid="canonical-artifact-disclosure"')
    expect(review).not.toMatch(/<details[^>]*data-testid="canonical-artifact-disclosure"[^>]*\sopen/u)
    expect(review).toContain("anchor.download = 'verify.canonical.json'")
    expect(review).toContain("type: 'application/json;charset=utf-8'")
    expect(review).not.toContain('verify.yaml')
    expect(review).toMatch(/canSign = computed[\s\S]{0,240}artifactOpened\.value[\s\S]{0,120}signingAcknowledged/)
  })

  it('bounds long evidence and keeps the shell stackable at 390px/1440px', () => {
    const layout = readSrc('src/views/stage5/VerifyWizardLayout.vue')
    const review = readSrc('src/views/stage5/Page55Review.vue')
    const suite = readSrc('src/views/stage5/SuiteRunnerPage.vue')
    expect(layout).toContain('grid min-w-0 max-w-full grid-cols-12')
    expect(layout).toContain('col-span-12 min-h-[60vh] min-w-0 max-w-full lg:col-span-8')
    expect(layout).toContain('col-span-12 min-w-0 max-w-full lg:col-span-4')
    expect(layout).not.toMatch(/overflow-x-(?:hidden|clip)/)
    expect(review).toContain('max-w-full overflow-auto')
    expect(suite).toContain('max-w-full overflow-auto')
    expect(`${layout}\n${review}\n${suite}`).not.toMatch(/min-w-\[(?:[4-9]\d|\d{3,})(?:px|rem)\]/)
  })
})
