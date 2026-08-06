import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { afterEach, describe, expect, it } from 'vitest'
import { t, useI18n } from '@/i18n/useI18n'

const HERE = dirname(fileURLToPath(import.meta.url))
const VALIDATE_BACKEND = readFileSync(
  resolve(HERE, '../../../../../py_glue/m13_py/server/validate.py'),
  'utf8',
)

const SLUGS = [
  'sensor-calibration',
  'actuator-latency',
  'power-budget',
  'telemetry-link',
] as const

afterEach(() => useI18n().setLocale('en'))

describe('Stage 7 exact route i18n', () => {
  it('resolves every English title and hint instead of exposing raw keys', () => {
    useI18n().setLocale('en')
    for (const slug of SLUGS) {
      for (const leaf of ['title', 'hint'] as const) {
        const key = `stage7.pages.${slug}.${leaf}`
        expect(t(key)).not.toBe(key)
        expect(t(key).length).toBeGreaterThan(3)
      }
    }
  })

  it('switches every exact route key to independently authored Arabic copy', () => {
    const english = Object.fromEntries(
      SLUGS.map((slug) => [slug, t(`stage7.pages.${slug}.title`)]),
    )
    useI18n().setLocale('ar')
    for (const slug of SLUGS) {
      const key = `stage7.pages.${slug}.title`
      expect(t(key)).not.toBe(key)
      expect(t(key)).not.toBe(english[slug])
      expect(t(`stage7.pages.${slug}.hint`)).not.toContain('stage7.pages')
    }
  })

  it('keeps Stage 7 chrome honest while the backend probes are synthetic', () => {
    expect(VALIDATE_BACKEND).toMatch(/synthetic measurements from the \*signed\* vehicle \+ mission records/)

    useI18n().setLocale('en')
    expect(t('stage7.headerSubtitle')).toContain('Record-derived validation gate')
    expect(t('stage7.headerSubtitle')).toContain('synthetic probes')
    expect(t('stage7.hilSuites')).toBe('Validation probes')
    expect(t('stage7.suites')).toBe('Probes')
    expect(`${t('stage7.headerSubtitle')} ${t('stage7.hilSuites')}`).not.toMatch(
      /hardware-in-the-loop|\bHIL\b/i,
    )

    useI18n().setLocale('ar')
    expect(t('stage7.headerSubtitle')).toContain('مُشتَقَّة مِن السِجِلّات')
    expect(t('stage7.headerSubtitle')).toContain('مَجَسّات تَخليقيَّة')
    expect(t('stage7.hilSuites')).toBe('مَجَسّات المُصادَقَة')
    expect(`${t('stage7.headerSubtitle')} ${t('stage7.hilSuites')}`).not.toContain('HIL')
  })
})
