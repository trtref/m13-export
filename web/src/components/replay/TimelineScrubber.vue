<!--
  R5.13 — Timeline scrubber.

  Slider-driven cursor over an archive's `[start_ns, end_ns]` range +
  play/pause/rate controls. Emits `seek` with the new cursor and
  delegates `play`, `pause`, `setRate` to the parent (which holds the
  composable state).

  @req SR-MCAP-001 SR-MCAP-003
-->
<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from '@/i18n/useI18n'

const { t } = useI18n()

interface Props {
  cursorNs: number
  startNs: number
  endNs: number
  isPlaying: boolean
  rate: number
  /** Disable the slider while the archive is loading. */
  loading?: boolean
}

const props = withDefaults(defineProps<Props>(), { loading: false })

const emit = defineEmits<{
  (e: 'seek', ns: number): void
  (e: 'seek-fraction', f: number): void
  (e: 'play'): void
  (e: 'pause'): void
  (e: 'rate-change', rate: number): void
}>()

const RATE_PRESETS = [0.25, 0.5, 1, 2, 4, 8]

const span = computed(() => props.endNs - props.startNs)
const fraction = computed(() => {
  if (span.value <= 0) return 0
  return (props.cursorNs - props.startNs) / span.value
})

function fmtSec(ns: number): string {
  return (ns / 1e9).toFixed(2)
}

function onInput(event: Event): void {
  const value = Number((event.target as HTMLInputElement).value)
  emit('seek-fraction', value)
}

function onPlayClick(): void {
  if (props.isPlaying) emit('pause')
  else emit('play')
}
</script>

<template>
  <section
    class="timeline-scrubber rounded-lg border border-zinc-200 bg-white p-3 shadow-sm dark:border-zinc-700 dark:bg-zinc-900"
    :aria-label="t('timelineScrubber.aria')"
  >
    <div class="flex items-center gap-3">
      <button
        type="button"
        class="rounded bg-sky-600 px-3 py-1 text-sm font-medium text-white hover:bg-sky-700 disabled:cursor-not-allowed disabled:bg-zinc-300"
        :disabled="props.loading || span <= 0"
        :aria-label="props.isPlaying ? t('timelineScrubber.pause') : t('timelineScrubber.play')"
        @click="onPlayClick"
      >
        <span aria-hidden="true">{{ props.isPlaying ? '⏸' : '▶' }}</span>
      </button>

      <span class="font-mono text-xs tabular-nums text-zinc-600 dark:text-zinc-400">
        {{ fmtSec(props.cursorNs - props.startNs) }} /
        {{ fmtSec(span) }} s
      </span>

      <input
        type="range"
        min="0"
        max="1"
        step="0.0001"
        :value="fraction"
        :disabled="props.loading || span <= 0"
        class="flex-1 accent-sky-500"
        :aria-label="t('timelineScrubber.cursorAria', { a: fmtSec(props.cursorNs - props.startNs), b: fmtSec(span) })"
        @input="onInput"
      />

      <select
        :value="props.rate"
        class="rounded border border-zinc-300 px-2 py-1 text-xs dark:border-zinc-700 dark:bg-zinc-800"
        @change="emit('rate-change', Number(($event.target as HTMLSelectElement).value))"
        :aria-label="t('timelineScrubber.rate')"
      >
        <option v-for="r in RATE_PRESETS" :key="r" :value="r">
          {{ r }}×
        </option>
      </select>
    </div>
  </section>
</template>
