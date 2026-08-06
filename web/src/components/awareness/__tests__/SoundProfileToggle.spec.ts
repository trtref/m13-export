/**
 * R5.14 J-R5.14.8 — Source-text contract tests for `SoundProfileToggle.vue`.
 *
 * Vue Test Utils + jsdom aren't installed in this repo (vitest runs in
 * node). Following the established pattern from
 * `gcs/__tests__/GlanceableStatusBar.spec.ts`, we lock the
 * source-level contracts a refactor would otherwise silently break.
 *
 * @req SR-UX-053, SR-UX-055
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { MESSAGES } from '@/i18n/messages'

const SRC = readFileSync(
  resolve(__dirname, '..', 'SoundProfileToggle.vue'),
  'utf-8',
)

// J-I18N.COMPONENTS wave 11 — the profile labels + details moved into
// the i18n catalogue (`soundProfile` namespace). The source-text asserts
// below verify the component references the `t()` keys + that the English
// catalogue still carries the canonical strings (the contract a refactor
// would otherwise silently break — same migration pattern as
// ApprovalGate).
const SP = (MESSAGES.en as Record<string, Record<string, string>>).soundProfile

describe('SoundProfileToggle source contracts', () => {
  it('imports SOUND_PROFILES + useSoundStore — never invents its own list', () => {
    expect(SRC).toContain('SOUND_PROFILES')
    expect(SRC).toContain('useSoundStore')
  })

  it('renders one button per profile via v-for over SOUND_PROFILES', () => {
    expect(SRC).toMatch(/v-for="p in SOUND_PROFILES"/)
  })

  it('routes every click through setProfile (no local state)', () => {
    expect(SRC).toContain('sound.setProfile(p)')
  })

  it('exposes a stable data-test selector for E2E', () => {
    expect(SRC).toContain('data-test="sound-profile-toggle"')
  })

  it('exposes per-profile data-testids for vitest selectors', () => {
    expect(SRC).toContain('`sound-profile-${p}`')
  })

  it('uses radiogroup + role=radio + aria-checked for accessibility', () => {
    expect(SRC).toContain('role="radiogroup"')
    expect(SRC).toContain('role="radio"')
    expect(SRC).toContain(':aria-checked="isActive(p)"')
  })

  it('shows muted hint when sound.muted is true', () => {
    expect(SRC).toMatch(/v-else-if="sound\.muted"/)
    expect(SRC).toContain("t('soundProfile.muted')")
    expect(SP.muted).toBe('Muted')
  })

  it('shows unsupported hint when Web Audio is unavailable', () => {
    expect(SRC).toMatch(/v-if="!sound\.supported"/)
    expect(SRC).toContain("t('soundProfile.webAudioUnavailable')")
    expect(SP.webAudioUnavailable).toBe('Web Audio unavailable')
  })

  it('shows acknowledged banner only on continuous + acknowledged', () => {
    expect(SRC).toMatch(/active === 'continuous' && sound\.acknowledged/)
    expect(SRC).toContain('data-testid="sound-profile-acknowledged"')
  })

  it('declares the four profile labels (via the i18n catalogue)', () => {
    // The PROFILE_LABELS computed maps each profile to its `t()` key;
    // the English catalogue carries the canonical labels.
    expect(SRC).toContain("silent:     t('soundProfile.silent')")
    expect(SRC).toContain("tick:       t('soundProfile.tick')")
    expect(SRC).toContain("beep:       t('soundProfile.beep')")
    expect(SRC).toContain("continuous: t('soundProfile.continuous')")
    expect(SP.silent).toBe('Silent')
    expect(SP.tick).toBe('Tick (heartbeat)')
    expect(SP.beep).toBe('Beep (caution+)')
    expect(SP.continuous).toBe('Continuous (emergency)')
  })

  it('declares per-profile help text (so a11y aria-label is informative)', () => {
    expect(SRC).toContain('PROFILE_DETAILS')
    expect(SP.silentDetail).toContain('No audio cues')
    expect(SP.tickDetail).toContain('Subtle 1 Hz tick')
    expect(SP.continuousDetail).toContain('Sustained tone at critical')
  })

  it('every aria-label combines label + detail (full sentence)', () => {
    // PROFILE_LABELS[p] and PROFILE_DETAILS[p] sit side-by-side in
    // a single aria-label template literal — the join character is
    // an em-dash. Lock the two interpolations + the dash together.
    expect(SRC).toMatch(/PROFILE_LABELS\[p\][^\n]{1,40}PROFILE_DETAILS\[p\]/)
    expect(SRC).toContain(':aria-label="`${PROFILE_LABELS[p]} — ${PROFILE_DETAILS[p]}`"')
  })

  it('exposes a "compact" size variant for dense panels', () => {
    expect(SRC).toContain("'compact'")
    expect(SRC).toContain('sound-profile-toggle--compact')
  })
})
