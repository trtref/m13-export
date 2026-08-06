<script setup lang="ts">
/**
 * R5.14 J-R5.14.8 — Sonification a11y indicator.
 *
 * A small visual badge that mirrors the sound store's state. Required
 * by acceptance criterion 5.8.4 ("A11y: visual indicator that sound
 * is enabled") so deaf operators always have a non-audio channel
 * confirming the audio cue stream is active.
 *
 * The badge has 4 states:
 *
 *     unsupported  Web Audio unavailable in this browser
 *     muted        operator hit the mute button
 *     silent       sound store running, profile = silent
 *     ready        profile set, no current alarm — green dot
 *     alarming     profile set + scheduler currently producing audio
 *                  (tick / beep / sustain) — pulsing accent dot
 *
 * Backend-First: reads `useSoundStore` directly; never computes
 * its own state. Pure presentation.
 *
 * @req SR-UX-053, SR-UX-055
 */
import { computed } from 'vue'

import { useSoundStore, type SoundProfile } from '../../stores/useSoundStore'
import { useI18n } from '@/i18n/useI18n'

const { t } = useI18n()
const sound = useSoundStore()

type IndicatorState = 'unsupported' | 'muted' | 'silent' | 'ready' | 'alarming'

const state = computed<IndicatorState>(() => {
  if (!sound.supported)              return 'unsupported'
  if (sound.muted)                   return 'muted'
  if (sound.profile === 'silent')    return 'silent'
  if (sound.isAlarming)              return 'alarming'
  return 'ready'
})

const PROFILE_GLYPH: Record<SoundProfile, string> = {
  silent:     '○',
  tick:       '·',
  beep:       '!',
  continuous: '!!',
}

const glyph = computed(() => PROFILE_GLYPH[sound.profile])

const ariaLabel = computed(() => {
  switch (state.value) {
    case 'unsupported': return t('soundIndicator.unsupported')
    case 'muted':       return t('soundIndicator.muted')
    case 'silent':      return t('soundIndicator.silent')
    case 'alarming':    return t('soundIndicator.alarming', { profile: sound.profile })
    case 'ready':       return t('soundIndicator.ready', { profile: sound.profile })
  }
  return t('soundIndicator.fallback')
})
</script>

<template>
  <span
    role="status"
    :aria-label="ariaLabel"
    :data-testid="`sound-indicator-${state}`"
    data-test="sound-indicator"
    :class="[
      'sound-indicator',
      `sound-indicator--${state}`,
    ]"
    :title="ariaLabel"
  >
    <span class="sound-indicator__dot" />
    <span class="sound-indicator__glyph" aria-hidden="true">{{ glyph }}</span>
  </span>
</template>

<style scoped>
.sound-indicator {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  padding: 0.15rem 0.45rem;
  border-radius: 999px;
  border: 1px solid rgba(148, 163, 184, 0.25);
  background: rgba(15, 23, 42, 0.4);
  color: rgba(226, 232, 240, 0.9);
  font-size: 0.6875rem;
  letter-spacing: 0.04em;
  line-height: 1;
}

.sound-indicator__dot {
  display: inline-block;
  width: 0.45rem;
  height: 0.45rem;
  border-radius: 999px;
  background: currentColor;
}

.sound-indicator__glyph {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-weight: 600;
}

.sound-indicator--unsupported { color: #6b7280; }
.sound-indicator--muted       { color: #f59e0b; }
.sound-indicator--silent      { color: #94a3b8; }
.sound-indicator--ready       { color: #10b981; }
.sound-indicator--alarming    {
  color: #38bdf8;
  animation: si-pulse 1.0s ease-in-out infinite;
}

@keyframes si-pulse {
  0%, 100% { opacity: 0.55; }
  50%      { opacity: 1.0;  }
}

@media (prefers-reduced-motion: reduce) {
  .sound-indicator--alarming { animation: none; opacity: 0.9; }
}
</style>
