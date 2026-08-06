/**
 * R5.14 J-R5.14.8 — Source-text contract tests for `SoundIndicator.vue`.
 *
 * Acceptance criterion 5.8.4 demands a visual indicator that audio
 * cues are enabled. This component carries that contract — every
 * refactor must preserve the 5 documented states + the a11y wiring.
 *
 * @req SR-UX-053, SR-UX-055
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { MESSAGES } from '@/i18n/messages'

const SRC = readFileSync(
  resolve(__dirname, '..', 'SoundIndicator.vue'),
  'utf-8',
)
const SI = (MESSAGES.en as Record<string, Record<string, string>>).soundIndicator

describe('SoundIndicator source contracts', () => {
  it('reads state from useSoundStore — no local re-classification', () => {
    expect(SRC).toContain('useSoundStore')
    expect(SRC).toMatch(/sound\.supported/)
    expect(SRC).toMatch(/sound\.muted/)
    expect(SRC).toMatch(/sound\.profile/)
    expect(SRC).toMatch(/sound\.isAlarming/)
  })

  it('declares the 5 documented indicator states', () => {
    for (const state of ['unsupported', 'muted', 'silent', 'ready', 'alarming']) {
      expect(SRC).toContain(`'${state}'`)
    }
  })

  it('exposes per-state data-testid for vitest / playwright selectors', () => {
    expect(SRC).toContain('`sound-indicator-${state}`')
  })

  it('exposes a stable data-test selector', () => {
    expect(SRC).toContain('data-test="sound-indicator"')
  })

  it('aria-label is informative for every state (i18n catalogue)', () => {
    // Strings moved to the i18n catalogue (J-I18N.COMPONENTS wave 17).
    // The component wires t('soundIndicator.<state>'); the EN catalogue
    // carries the informative copy the a11y contract demands.
    expect(SRC).toContain("t('soundIndicator.unsupported')")
    expect(SRC).toContain("t('soundIndicator.muted')")
    expect(SRC).toContain("t('soundIndicator.silent')")
    expect(SRC).toContain("t('soundIndicator.alarming'")
    expect(SRC).toContain("t('soundIndicator.ready'")
    expect(SI.unsupported).toContain('Audio cues unavailable')
    expect(SI.muted).toContain('Audio cues muted')
    expect(SI.silent).toContain('Audio cues set to silent')
    expect(SI.alarming).toContain('Audio cue active')
    expect(SI.ready).toContain('Audio cues ready')
  })

  it('respects prefers-reduced-motion for the alarming pulse', () => {
    expect(SRC).toContain('prefers-reduced-motion: reduce')
    expect(SRC).toMatch(/animation:\s*none/)
  })

  it('every profile gets a unique glyph (so colour-blind users still differentiate)', () => {
    expect(SRC).toMatch(/silent:\s*'○'/)
    expect(SRC).toMatch(/tick:\s*'·'/)
    expect(SRC).toMatch(/beep:\s*'!'/)
    expect(SRC).toMatch(/continuous:\s*'!!'/)
  })

  it('uses role=status so screen-readers announce changes politely', () => {
    expect(SRC).toContain('role="status"')
  })
})
