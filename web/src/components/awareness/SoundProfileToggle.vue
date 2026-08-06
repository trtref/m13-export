<script setup lang="ts">
/**
 * R5.14 J-R5.14.8 — Sound profile toggle.
 *
 * Pure UI for picking which of the four sonification profiles the
 * `useSoundStore` should run under:
 *
 *     silent      no cues, ever
 *     tick        1 Hz heartbeat
 *     beep        beeps at warning+
 *     continuous  sustained tone at critical until acknowledge()
 *
 * Backend-First: this component never invents a profile — it only
 * exposes `useSoundStore.setProfile(...)`. The store remains the
 * single source of truth (persisted in localStorage).
 *
 * Per SR-UX-055, every visual / audible addition must be opt-in. The
 * default profile is `silent`, so an operator who never opens this
 * toggle never hears anything.
 *
 * @req SR-UX-053, SR-UX-055
 */
import { computed } from 'vue'

import {
  SOUND_PROFILES,
  useSoundStore,
  type SoundProfile,
} from '../../stores/useSoundStore'
import { useI18n } from '@/i18n/useI18n'

const { t } = useI18n()

interface Props {
  /** Visual scale. Use ``compact`` inside dense panels. */
  size?: 'compact' | 'comfortable'
}

const props = withDefaults(defineProps<Props>(), {
  size: 'comfortable',
})

const sound = useSoundStore()

const PROFILE_LABELS = computed<Record<SoundProfile, string>>(() => ({
  silent:     t('soundProfile.silent'),
  tick:       t('soundProfile.tick'),
  beep:       t('soundProfile.beep'),
  continuous: t('soundProfile.continuous'),
}))

const PROFILE_DETAILS = computed<Record<SoundProfile, string>>(() => ({
  silent:     t('soundProfile.silentDetail'),
  tick:       t('soundProfile.tickDetail'),
  beep:       t('soundProfile.beepDetail'),
  continuous: t('soundProfile.continuousDetail'),
}))

const active = computed<SoundProfile>(() => sound.profile)

function selectProfile(p: SoundProfile): void {
  sound.setProfile(p)
}

function isActive(p: SoundProfile): boolean {
  return active.value === p
}

const wrapperClass = computed(() => [
  'sound-profile-toggle',
  `sound-profile-toggle--${props.size}`,
])
</script>

<template>
  <div
    :class="wrapperClass"
    role="radiogroup"
    :aria-label="t('soundProfile.aria')"
    data-test="sound-profile-toggle"
  >
    <div class="sound-profile-toggle__header">
      <span class="sound-profile-toggle__title">{{ t('soundProfile.audioCues') }}</span>
      <span
        v-if="!sound.supported"
        class="sound-profile-toggle__hint sound-profile-toggle__hint--warn"
      >
        {{ t('soundProfile.webAudioUnavailable') }}
      </span>
      <span
        v-else-if="sound.muted"
        class="sound-profile-toggle__hint sound-profile-toggle__hint--mute"
      >
        {{ t('soundProfile.muted') }}
      </span>
      <span
        v-else-if="sound.enabled"
        class="sound-profile-toggle__hint sound-profile-toggle__hint--on"
        :data-testid="`sound-profile-active-${active}`"
      >
        {{ t('soundProfile.on', { label: PROFILE_LABELS[active] }) }}
      </span>
    </div>

    <div class="sound-profile-toggle__row">
      <button
        v-for="p in SOUND_PROFILES"
        :key="p"
        type="button"
        role="radio"
        :aria-checked="isActive(p)"
        :aria-label="`${PROFILE_LABELS[p]} — ${PROFILE_DETAILS[p]}`"
        :data-testid="`sound-profile-${p}`"
        :class="[
          'sound-profile-toggle__button',
          isActive(p) ? 'sound-profile-toggle__button--active' : '',
        ]"
        :title="PROFILE_DETAILS[p]"
        @click="selectProfile(p)"
      >
        {{ PROFILE_LABELS[p] }}
      </button>
    </div>

    <p class="sound-profile-toggle__detail">
      {{ PROFILE_DETAILS[active] }}
    </p>

    <div
      v-if="active === 'continuous' && sound.acknowledged"
      class="sound-profile-toggle__ack"
      data-testid="sound-profile-acknowledged"
    >
      {{ t('soundProfile.ackBanner') }}
    </div>
  </div>
</template>

<style scoped>
.sound-profile-toggle {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
  padding: 0.75rem 1rem;
  background: rgba(15, 23, 42, 0.4);
  border: 1px solid rgba(148, 163, 184, 0.2);
  border-radius: 0.5rem;
  color: rgba(226, 232, 240, 0.92);
  font-size: 0.8125rem;
}

.sound-profile-toggle--compact {
  padding: 0.5rem 0.75rem;
  font-size: 0.75rem;
}

.sound-profile-toggle__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
}

.sound-profile-toggle__title {
  font-weight: 600;
  letter-spacing: 0.04em;
  text-transform: uppercase;
  font-size: 0.6875rem;
  color: rgba(226, 232, 240, 0.7);
}

.sound-profile-toggle__hint {
  font-size: 0.6875rem;
  letter-spacing: 0.04em;
}
.sound-profile-toggle__hint--on   { color: #10b981; }
.sound-profile-toggle__hint--mute { color: #f59e0b; }
.sound-profile-toggle__hint--warn { color: #dc2626; }

.sound-profile-toggle__row {
  display: flex;
  flex-wrap: wrap;
  gap: 0.25rem;
}

.sound-profile-toggle__button {
  flex: 1 1 auto;
  min-width: 5.5rem;
  padding: 0.35rem 0.6rem;
  background: rgba(15, 23, 42, 0.5);
  border: 1px solid rgba(148, 163, 184, 0.25);
  border-radius: 0.375rem;
  color: rgba(226, 232, 240, 0.85);
  font-size: 0.75rem;
  font-weight: 500;
  cursor: pointer;
  transition: background 120ms ease-out, border-color 120ms ease-out;
}
.sound-profile-toggle__button:hover  { background: rgba(15, 23, 42, 0.75); }
.sound-profile-toggle__button:focus-visible {
  outline: 2px solid #38bdf8;
  outline-offset: 2px;
}

.sound-profile-toggle__button--active {
  background: rgba(56, 189, 248, 0.18);
  border-color: rgba(56, 189, 248, 0.6);
  color: #e0f2fe;
}

.sound-profile-toggle__detail {
  font-size: 0.6875rem;
  color: rgba(148, 163, 184, 0.85);
  line-height: 1.4;
  margin: 0;
}

.sound-profile-toggle__ack {
  font-size: 0.6875rem;
  color: #fbbf24;
  background: rgba(245, 158, 11, 0.12);
  border: 1px solid rgba(245, 158, 11, 0.4);
  border-radius: 0.375rem;
  padding: 0.3rem 0.5rem;
}
</style>
