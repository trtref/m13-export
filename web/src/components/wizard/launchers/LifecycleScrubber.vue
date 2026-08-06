<script setup lang="ts">
/**
 * `LifecycleScrubber` — slider UI to scrub a launcher through its
 * lifecycle phases.
 *
 * J-R7.21.17 — drives `LauncherComposer.vue`'s per-frame animation by
 * emitting a normalised position in [0, 1] back to Page 2.3, which
 * forwards it as a prop to the composer. The composer maps the
 * position to a `LifecycleState` via `useLauncherLifecycle` and feeds
 * it to `animateLauncher` once per animation frame.
 *
 * Affordances:
 *
 *   * Native HTML `<input type="range">` for the slider — works with
 *     keyboard (←/→ for fine, PgUp/PgDn for coarse), screen readers,
 *     and pointer drag. Step = 0.001 (~250 stops) for smooth scrubs.
 *   * Phase tick marks below the slider, anchored to
 *     `phaseStartPositions()` from the lifecycle composable. Clicking
 *     a tick jumps to that phase boundary (one of the four canonical
 *     scene transitions Phase A's 6-state machine emits).
 *   * Play / Pause toggle that drives the scrubber forward at 1×
 *     real-time (1 unit / `totalDuration_s` seconds) using a
 *     `requestAnimationFrame` loop.
 *   * Reset button returns the scrubber to t=0 (the Attached anchor).
 *   * Live phase + alpha readout for the operator + the J-R7.21.21
 *     e2e Playwright tests.
 *
 * Accessibility:
 *
 *   * The range input carries `aria-valuetext` reporting the current
 *     phase + alpha so screen readers announce scrub progress in a
 *     meaningful unit ("Ignition, 32%") rather than "0.57".
 *   * Play / Pause / Reset are real `<button>` elements — Tab + Enter
 *     activate natively.
 *   * `aria-label` on the slider explains the metaphor ("Launcher
 *     lifecycle scrubber, Attached → Free").
 *
 * @req SR-LAUNCH-3D-003
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import {
  computeLifecycleState,
  phaseInfo,
  phasesForArchetype,
  phaseStartPositions,
  type LifecyclePhase,
} from '@/composables/useLauncherLifecycle'
import type { LauncherArchetype } from '@/types/rocket'
import { useI18n } from '@/i18n/useI18n'

const { t } = useI18n()

const props = withDefaults(
  defineProps<{
    /** Total animation duration in seconds. Defaults to 4.0 s. */
    totalDuration_s?: number
    /**
     * Disable the scrubber UI (e.g. when no launcher archetype is
     * picked). Disabled scrubber still renders so the layout is
     * stable; play / scrub / reset are all gated.
     */
    disabled?: boolean
    /**
     * Selected launcher archetype — drives WHICH lifecycle phases the scrubber
     * shows (J-R7.21.21-F8). A `tube` omits the TEL-only Erecting/Aligned
     * phases; `tel` shows all 6. `null` ⇒ the generic full 6-phase set.
     */
    archetype?: LauncherArchetype | null
    /**
     * J-LAUNCH-PREVIEW-UNIFY-PLAY — when `true`, the scrubber hides its
     * own Play / Pause / Reset buttons and surrenders playback control
     * to the parent (which drives `position_s` from the flight cursor
     * so one Play button advances both the lifecycle pose and the rocket).
     * The slider remains active for manual scrubbing.
     */
    hidePlayControls?: boolean
    /**
     * J-LAUNCH-PREVIEW-UNIFY-PLAY — controlled mode. When set to a
     * finite number, the displayed position mirrors this prop instead
     * of the internal `position_s` ref; the internal ref stays in sync
     * so the existing `update:position` / `phase-change` emit logic is
     * unchanged. Manual slider drag overrides the prop until the next
     * external update (parent decides whether to honour the override).
     */
    position_s?: number | null
  }>(),
  {
    totalDuration_s: 4.0,
    disabled: false,
    archetype: null,
    hidePlayControls: false,
    position_s: null,
  },
)

const emit = defineEmits<{
  /**
   * Emitted whenever the scrubber position changes (manual scrub or
   * play loop tick). Position is in `[0, totalDuration_s]` seconds.
   */
  (e: 'update:position', t: number): void
  /**
   * Emitted whenever the lifecycle phase crosses a boundary. Lets the
   * page show a phase-specific banner / toast without the cost of a
   * deep watch on the position-derived phase.
   */
  (e: 'phase-change', phase: LifecyclePhase): void
}>()

// ── Position state ──────────────────────────────────────────────────
const position_s = ref(0)
const lastPhase = ref<LifecyclePhase>('attached')
let syncingExternalPosition = false

// J-LAUNCH-PREVIEW-UNIFY-PLAY — sync the internal position to the
// controlled prop when the parent drives playback (flight cursor →
// platform lifecycle in lockstep). Watch is one-way (prop → ref) so
// manual slider drag still emits `update:position` and the parent
// decides whether to honour the override. `immediate: true` so an
// initial-mount prop value (e.g. `position_s=1.5` on first render)
// reaches the slider without waiting for a subsequent prop change.
watch(
  () => props.position_s,
  (next) => {
    if (typeof next === 'number' && Number.isFinite(next)) {
      const clamped = Math.max(0, Math.min(props.totalDuration_s, next))
      if (position_s.value !== clamped) {
        // A controlled prop update is playback state, not operator input.
        // Without this guard the position watcher emitted update:position
        // back to the parent, which interpreted the echo as a manual scrub
        // override and froze the lifecycle at its first playback frame.
        syncingExternalPosition = true
        position_s.value = clamped
        syncingExternalPosition = false
      }
    }
  },
  { immediate: true },
)

// J-R7.21.21-F8 — the phase subset the selected archetype actually traverses.
const activePhases = computed(() => phasesForArchetype(props.archetype))

const lifecycleState = computed(() =>
  computeLifecycleState(position_s.value, props.totalDuration_s, activePhases.value),
)

const sliderValue = computed({
  get: () => position_s.value,
  set: (v: number) => {
    if (props.disabled) return
    position_s.value = v
  },
})

watch(position_s, (t) => {
  if (!syncingExternalPosition) emit('update:position', t)
  const phase = computeLifecycleState(t, props.totalDuration_s, activePhases.value).phase
  if (phase !== lastPhase.value) {
    lastPhase.value = phase
    emit('phase-change', phase)
  }
}, { flush: 'sync' })

// ── Play / Pause state ──────────────────────────────────────────────
const isPlaying = ref(false)
let raf = 0
let lastFrameMs = 0

function tick(nowMs: number) {
  if (!isPlaying.value || props.disabled) {
    raf = 0
    return
  }
  raf = requestAnimationFrame(tick)
  const dtMs = lastFrameMs > 0 ? nowMs - lastFrameMs : 16
  lastFrameMs = nowMs
  const next = position_s.value + dtMs / 1000
  if (next >= props.totalDuration_s) {
    position_s.value = props.totalDuration_s
    isPlaying.value = false
    raf = 0
  } else {
    position_s.value = next
  }
}

function togglePlay() {
  if (props.disabled) return
  // If we're already at the end, restart from t=0 so the operator can
  // replay the animation without manually resetting first.
  if (!isPlaying.value && position_s.value >= props.totalDuration_s) {
    position_s.value = 0
  }
  isPlaying.value = !isPlaying.value
  if (isPlaying.value) {
    lastFrameMs = 0
    raf = requestAnimationFrame(tick)
  }
}

function reset() {
  if (props.disabled) return
  isPlaying.value = false
  position_s.value = 0
  if (raf) {
    cancelAnimationFrame(raf)
    raf = 0
  }
}

function jumpToPhase(p: LifecyclePhase) {
  if (props.disabled) return
  const positions = phaseStartPositions(activePhases.value)
  const found = positions.find((entry) => entry.phase === p)
  if (!found) return
  position_s.value = found.position * props.totalDuration_s
}

onMounted(() => {
  // No-op — RAF is started on demand when the operator hits play.
})

onBeforeUnmount(() => {
  if (raf) cancelAnimationFrame(raf)
})

// ── Derived UI helpers ──────────────────────────────────────────────
const phaseLabel = computed(() => {
  const info = phaseInfo(lifecycleState.value.phase)
  return info ? info.label : t('lifecycleScrubber.attached')
})

const ariaValueText = computed(() => {
  const a = Math.round(lifecycleState.value.alpha * 100)
  return t('lifecycleScrubber.valueText', { phase: phaseLabel.value, a })
})

// Tick marks for the operator — one per phase transition.
const phaseTicks = computed(() =>
  phaseStartPositions(activePhases.value)
    .filter((entry) => entry.position > 0 && entry.position < 1)
    .map((entry) => ({
      phase: entry.phase,
      position: entry.position * 100, // CSS percentage
      label: phaseInfo(entry.phase)?.label ?? entry.phase,
    })),
)
</script>

<template>
  <div
    class="flex flex-col gap-2 rounded-md border border-line bg-graphite-surface/30 p-3"
    data-testid="lifecycle-scrubber"
    :data-disabled="disabled ? 'true' : 'false'"
  >
    <!-- ── Header: phase + global progress readout ─────────────── -->
    <div class="flex items-center justify-between">
      <div class="flex items-baseline gap-3">
        <span class="text-2xs uppercase tracking-wide text-text-muted">
          {{ t('lifecycleScrubber.lifecycle') }}
        </span>
        <span
          class="font-mono text-xs text-accent"
          data-testid="scrubber-phase-readout"
        >
          {{ phaseLabel }}
        </span>
        <span
          class="font-mono text-2xs text-text-muted"
          data-testid="scrubber-alpha-readout"
        >
          {{ Math.round(lifecycleState.alpha * 100) }}%
        </span>
      </div>
      <div
        v-if="!hidePlayControls"
        class="flex gap-2"
        data-testid="scrubber-play-controls"
      >
        <button
          type="button"
          class="rounded border border-line px-2 py-1 text-2xs text-text-secondary hover:bg-graphite-deeper focus:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 disabled:opacity-40"
          :disabled="disabled"
          :aria-pressed="isPlaying"
          :aria-label="isPlaying ? t('lifecycleScrubber.pauseAria') : t('lifecycleScrubber.playAria')"
          data-testid="scrubber-play-button"
          @click="togglePlay"
        >
          {{ isPlaying ? t('lifecycleScrubber.pause') : t('lifecycleScrubber.play') }}
        </button>
        <button
          type="button"
          class="rounded border border-line px-2 py-1 text-2xs text-text-secondary hover:bg-graphite-deeper focus:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 disabled:opacity-40"
          :disabled="disabled"
          :aria-label="t('lifecycleScrubber.resetAria')"
          data-testid="scrubber-reset-button"
          @click="reset"
        >
          {{ t('lifecycleScrubber.reset') }}
        </button>
      </div>
    </div>

    <!-- ── Slider + phase ticks ─────────────────────────────────── -->
    <div class="relative">
      <input
        v-model.number="sliderValue"
        type="range"
        :min="0"
        :max="totalDuration_s"
        step="0.001"
        :disabled="disabled"
        class="block w-full accent-accent disabled:opacity-40"
        :aria-label="t('lifecycleScrubber.sliderAria', { n: totalDuration_s.toFixed(1) })"
        :aria-valuetext="ariaValueText"
        data-testid="scrubber-slider"
      />
      <!-- Phase tick marks anchored at 25% / 50% / 75% of the slider
           track (the four motion phase boundaries). -->
      <div class="relative mt-1 h-4 select-none">
        <button
          v-for="tick in phaseTicks"
          :key="tick.phase"
          type="button"
          class="absolute -translate-x-1/2 text-2xs text-text-muted hover:text-text-secondary focus:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 disabled:cursor-not-allowed disabled:opacity-40"
          :style="{ left: tick.position + '%' }"
          :disabled="disabled"
          :aria-label="t('lifecycleScrubber.jumpAria', { label: tick.label })"
          :data-testid="`scrubber-tick-${tick.phase}`"
          @click="jumpToPhase(tick.phase)"
        >
          {{ tick.label }}
        </button>
      </div>
    </div>
  </div>
</template>
