<!--
  J-PMV Phase 4 -- shared PreviewMultiView playback controls.

  Stateless by design: the future orchestrator owns usePreviewTimeCursor()
  and wires these events to that composable.
-->
<script setup lang="ts">
import { computed } from "vue";
import { Pause, Play, RotateCcw } from "lucide-vue-next";

import { useI18n } from "@/i18n/useI18n";
import { PREVIEW_PLAY_SPEEDS } from "@/composables/usePreviewTimeCursor";

interface Props {
  currentTimeS: number;
  startS: number;
  endS: number;
  isPlaying: boolean;
  playSpeed: number;
  canPlay?: boolean;
  waitingForRange?: boolean;
  stepS?: number;
  speedOptions?: readonly number[];
}

const props = withDefaults(defineProps<Props>(), {
  canPlay: true,
  waitingForRange: false,
  stepS: 0.01,
  speedOptions: () => [...PREVIEW_PLAY_SPEEDS],
});

const emit = defineEmits<{
  (e: "toggle-play"): void;
  (e: "reset"): void;
  (e: "seek", t_s: number): void;
  (e: "seek-fraction", fraction: number): void;
  (e: "speed-change", speed: number): void;
}>();

const { t } = useI18n();

const minTime = computed(() => finiteOr(props.startS, 0));
const maxTime = computed(() =>
  Math.max(minTime.value, finiteOr(props.endS, minTime.value)),
);
const duration = computed(() => maxTime.value - minTime.value);
const canScrub = computed(() => props.canPlay && duration.value > 0);
const clampedTime = computed(() =>
  Math.min(
    maxTime.value,
    Math.max(minTime.value, finiteOr(props.currentTimeS, minTime.value)),
  ),
);
const speedOptions = computed(() =>
  props.speedOptions.length > 0 ? props.speedOptions : PREVIEW_PLAY_SPEEDS,
);
const canReset = computed(() => clampedTime.value > minTime.value + 1e-9);
const scrubberAria = computed(() =>
  t("previewPlayControls.scrubber", {
    current: formatSeconds(clampedTime.value - minTime.value),
    duration: formatSeconds(duration.value),
  }),
);

function onScrubInput(event: Event): void {
  const value = Number((event.target as HTMLInputElement).value);
  if (!Number.isFinite(value)) return;
  emitScrub(value);
}

function emitScrub(value: number): void {
  const clamped = Math.min(maxTime.value, Math.max(minTime.value, value));
  emit("seek", clamped);
  emit(
    "seek-fraction",
    duration.value > 0 ? (clamped - minTime.value) / duration.value : 0,
  );
}

/**
 * A bounded terminal reconstruction is usually off the regular history grid
 * (for example 2.865027 s with a 0.01 s history cadence). A native range input
 * whose `step` is that cadence cannot select its own `max`, so the handle looks
 * finished while the replay remains on the penultimate airborne sample.
 * `step="any"` makes the exact endpoint reachable; this handler preserves the
 * source cadence for keyboard arrows and makes Home/End deterministic.
 */
function onScrubKeydown(event: KeyboardEvent): void {
  const stepS =
    Number.isFinite(props.stepS) && props.stepS > 0 ? props.stepS : 0.01;
  let next: number | null = null;
  switch (event.key) {
    case "Home":
      next = minTime.value;
      break;
    case "End":
      next = maxTime.value;
      break;
    case "ArrowLeft":
    case "ArrowDown":
      next = clampedTime.value - stepS;
      break;
    case "ArrowRight":
    case "ArrowUp":
      next = clampedTime.value + stepS;
      break;
    case "PageDown":
      next = clampedTime.value - stepS * 10;
      break;
    case "PageUp":
      next = clampedTime.value + stepS * 10;
      break;
    default:
      return;
  }
  event.preventDefault();
  emitScrub(next);
}

function onSpeedClick(speed: number): void {
  if (!Number.isFinite(speed) || speed <= 0) return;
  emit("speed-change", speed);
}

function formatSeconds(value: number): string {
  const v = Math.max(0, finiteOr(value, 0));
  return v >= 100 ? v.toFixed(1) : v.toFixed(2);
}

function finiteOr(value: number, fallback: number): number {
  return Number.isFinite(value) ? value : fallback;
}
</script>

<template>
  <section
    class="preview-play-controls rounded-lg border border-line bg-graphite-surface/60 p-3"
    data-testid="preview-play-controls"
    :data-state="
      props.waitingForRange
        ? 'waiting-for-range'
        : props.isPlaying
          ? 'playing'
          : 'paused'
    "
    :aria-label="t('previewPlayControls.aria')"
  >
    <div class="flex min-h-9 items-center gap-3">
      <button
        type="button"
        class="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-accent text-graphite-deeper transition-shadow hover:shadow-[0_4px_18px_rgba(79,184,214,0.30)] disabled:cursor-not-allowed disabled:opacity-45"
        data-testid="preview-play-toggle"
        data-action="toggle-preview-playback"
        :disabled="!props.canPlay"
        :aria-pressed="props.isPlaying"
        :aria-label="
          props.isPlaying
            ? t('previewPlayControls.pause')
            : t('previewPlayControls.play')
        "
        :title="
          props.isPlaying
            ? t('previewPlayControls.pause')
            : t('previewPlayControls.play')
        "
        @click="emit('toggle-play')"
      >
        <Pause v-if="props.isPlaying" :size="13" :stroke-width="2" />
        <Play v-else :size="13" :stroke-width="2" />
      </button>

      <button
        type="button"
        class="grid h-8 w-8 shrink-0 place-items-center rounded-full border border-line bg-graphite-deeper/40 text-text-secondary transition-colors hover:border-text-muted hover:text-text-primary disabled:cursor-not-allowed disabled:opacity-45"
        data-testid="preview-reset"
        data-action="reset-preview-playback"
        :disabled="!canReset"
        :aria-label="t('previewPlayControls.restart')"
        :title="t('previewPlayControls.restart')"
        @click="emit('reset')"
      >
        <RotateCcw :size="13" :stroke-width="1.8" />
      </button>

      <span
        class="w-[8.5rem] shrink-0 text-right font-mono text-2xs tabular-nums text-text-muted"
        data-testid="preview-time-readout"
      >
        {{ formatSeconds(clampedTime - minTime) }} /
        {{ formatSeconds(duration) }} s
      </span>

      <input
        type="range"
        class="min-w-0 flex-1 accent-accent"
        data-testid="preview-time-scrubber"
        :min="minTime"
        :max="maxTime"
        step="any"
        :value="clampedTime"
        :disabled="!canScrub"
        :aria-label="scrubberAria"
        @input="onScrubInput"
        @keydown="onScrubKeydown"
      />

      <div
        class="flex shrink-0 items-center gap-1"
        data-testid="preview-speed-controls"
        role="group"
        :aria-label="t('timelineScrubber.rate')"
      >
        <span class="text-2xs text-text-muted" aria-hidden="true">×</span>
        <button
          v-for="speed in speedOptions"
          :key="speed"
          type="button"
          class="min-w-8 rounded px-2 py-1 font-mono text-3xs tabular-nums transition-colors"
          :class="
            props.playSpeed === speed
              ? 'bg-accent/[0.10] text-accent ring-1 ring-accent/40'
              : 'text-text-muted hover:text-text-primary'
          "
          :aria-pressed="props.playSpeed === speed"
          :aria-label="t('previewPlayControls.speed', { speed })"
          :data-speed="speed"
          @click="onSpeedClick(speed)"
        >
          {{ speed }}
        </button>
      </div>
    </div>

    <div
      v-if="props.waitingForRange"
      class="mt-2 text-3xs uppercase tracking-wide text-text-tertiary"
      data-testid="preview-waiting-for-range"
    >
      {{ t("previewPlayControls.waitingForRange") }}
    </div>
  </section>
</template>
