<script setup lang="ts">
// SPDX-License-Identifier: Apache-2.0
//
// J-MOC Phase 3 -- launcher release metric HUD overlay on the cinematic view.
//
// Reads `source.metadata.launcher_release_metrics` (exit_velocity_mps,
// tip_off_omega_rad_s, initial_dispersion_cep_m, release_time_s) and renders
// a small absolute-positioned badge in the top-left of the cinematic
// foreground. Highlights the "RELEASE" tick when |currentTimeS - release_time_s|
// is within a small window so the operator can see the same metric land
// across cinema / charts / map at the same instant.

import { computed } from 'vue'
import type { TrajectorySource } from '@/lib/preview/trajectoryTypes'

const props = withDefaults(
  defineProps<{
    source: TrajectorySource | null
    currentTimeS: number
    /** Half-width of the "at release" highlight window (s). */
    releaseHighlightWindowS?: number
  }>(),
  {
    releaseHighlightWindowS: 0.05,
  },
)

const metrics = computed(() => props.source?.metadata.launcher_release_metrics ?? null)
const currentSpeedMps = computed(() => {
  const speed = props.source?.tickAt(props.currentTimeS)?.speed
  return firstFinite(speed)
})

const hasAnyMetric = computed(() => {
  const m = metrics.value
  if (!m) return false
  return (
    isFiniteNumber(m.release_time_s) ||
    isFiniteNumber(m.exit_velocity_mps) ||
    isFiniteNumber(m.tip_off_omega_rad_s) ||
    isFiniteNumber(m.initial_dispersion_cep_m)
  )
})

const releaseTimeS = computed(() => firstFinite(metrics.value?.release_time_s))
const exitVelMps = computed(() => firstFinite(metrics.value?.exit_velocity_mps))
const tipOffOmega = computed(() => firstFinite(metrics.value?.tip_off_omega_rad_s))
const cepRadiusM = computed(() => firstFinite(metrics.value?.initial_dispersion_cep_m))

const atRelease = computed(() => {
  const t = releaseTimeS.value
  if (t == null) return false
  return Math.abs(props.currentTimeS - t) <= props.releaseHighlightWindowS
})

const passedRelease = computed(() => {
  const t = releaseTimeS.value
  if (t == null) return false
  return props.currentTimeS >= t
})

function isFiniteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value)
}

function firstFinite(value: number | undefined | null): number | null {
  return isFiniteNumber(value) ? value : null
}

function formatNumber(value: number | null, digits: number, unit: string): string {
  if (value == null) return '—'
  return `${value.toFixed(digits)} ${unit}`
}
</script>

<template>
  <aside
    v-if="hasAnyMetric"
    class="pointer-events-none absolute left-4 top-4 z-20 grid w-56 grid-cols-2 gap-1 rounded-md border border-line/70 bg-graphite/85 px-3 py-2 font-mono text-2xs text-text-secondary shadow-lg backdrop-blur-md"
    :class="atRelease ? 'border-warning/70 ring-1 ring-warning/40' : ''"
    data-testid="preview-launcher-release-overlay"
    :data-at-release="atRelease ? 'true' : 'false'"
    :data-passed-release="passedRelease ? 'true' : 'false'"
  >
    <header class="col-span-2 flex items-center justify-between gap-2 border-b border-line/60 pb-1">
      <span class="text-3xs uppercase tracking-wider text-text-tertiary">
        Launcher release
      </span>
      <span
        v-if="releaseTimeS != null"
        class="font-semibold tabular-nums"
        :class="atRelease ? 'text-warning' : passedRelease ? 'text-text-primary' : 'text-text-tertiary'"
        data-testid="preview-launcher-release-status"
      >
        {{ atRelease ? 'RELEASE' : passedRelease ? 'POST' : 'PRE' }}
      </span>
    </header>

    <div class="text-3xs uppercase text-text-tertiary">
      t_release
    </div>
    <div
      class="text-right tabular-nums"
      data-testid="preview-launcher-release-time"
    >
      {{ formatNumber(releaseTimeS, 2, 's') }}
    </div>

    <div class="text-3xs uppercase text-text-tertiary">
      v_exit
    </div>
    <div
      class="text-right tabular-nums"
      data-testid="preview-launcher-exit-velocity"
    >
      {{ formatNumber(exitVelMps, 1, 'm/s') }}
    </div>

    <div class="text-3xs uppercase text-text-tertiary">
      v(t)
    </div>
    <div
      class="text-right tabular-nums text-accent"
      data-testid="preview-launcher-current-speed"
    >
      {{ formatNumber(currentSpeedMps, 1, 'm/s') }}
    </div>

    <div class="text-3xs uppercase text-text-tertiary">
      ω tip-off
    </div>
    <div
      class="text-right tabular-nums"
      data-testid="preview-launcher-tip-off-omega"
    >
      {{ formatNumber(tipOffOmega, 3, 'rad/s') }}
    </div>

    <div class="text-3xs uppercase text-text-tertiary">
      CEP
    </div>
    <div
      class="text-right tabular-nums"
      data-testid="preview-launcher-cep"
    >
      {{ formatNumber(cepRadiusM, 1, 'm') }}
    </div>
  </aside>
</template>
