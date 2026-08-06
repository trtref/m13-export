<script setup lang="ts">
/**
 * CrashSummaryPanel.vue — R4.5.6 — Post-impact summary overlay.
 *
 * Centred glass panel that materialises once the ``CrashDetector`` fires.
 * Shows the flight's peak KPIs (apogee, max-Q, max-G, max Mach, flight
 * time) plus the impact conditions (velocity, phase). Three action
 * buttons close the loop:
 *   * **Save Flight** → emits ``save`` so the parent Cinema can hand
 *     the run to `/api/flights/save` (or the local storage shim).
 *   * **Replay** → emits ``replay`` to rewind the Cinema.
 *   * **Retry with Suggested Fix** → calls POST /api/design/retry
 *     with telemetry frames and shows the result inline (R9.3.3).
 *
 * The component is display-only; all state lives in the parent.
 *
 * @req SR-UX-067 (HUD/Cinema share one snapshot source — panel reads
 *                 the aggregated FlightStats + CrashEvent directly)
 * @req SR-RETRY-ENDPOINT-001
 */
import { computed, ref } from 'vue'
import { Activity, Gauge, Mountain, RefreshCw, RotateCcw, Save, Target, Timer, Wind, X } from 'lucide-vue-next'
import type { FlightStats, CrashEvent } from '@/components/playground/crashDetector'
import { flightPhaseLabel, fmtCompact } from '@/components/playground/useSimHud'
import { retryDesign, type RetryResponse } from '@/api/designRetry'
import type { TelemetrySample } from '@/lib/mock-telemetry'
import { t } from '@/i18n/useI18n'

interface Props {
  stats: FlightStats
  event: CrashEvent
  /** Telemetry samples from the run — used to build the retry request. */
  telemetrySamples?: TelemetrySample[] | null
}

const props = defineProps<Props>()
const emit = defineEmits<{
  (e: 'save'): void
  (e: 'replay'): void
  (e: 'dismiss'): void
}>()

const retryLoading = ref(false)
const retryResult = ref<RetryResponse | null>(null)
const retryError = ref<string | null>(null)

const hasFrames = computed(() =>
  Array.isArray(props.telemetrySamples) && props.telemetrySamples.length > 0,
)

const retryStatusLabel = computed(() => {
  if (!retryResult.value) return ''
  switch (retryResult.value.final_status) {
    case 'resolved':
      return t('crashSummary.statusResolved')
    case 'improved':
      return t('crashSummary.statusImproved', { n: retryResult.value.total_attempts })
    case 'infeasible':
      return t('crashSummary.statusInfeasible', { n: retryResult.value.total_attempts })
    case 'max_retries':
      return t('crashSummary.statusMaxRetries', { n: retryResult.value.total_attempts })
    case 'not_implemented':
      return t('crashSummary.statusNotImplemented')
    default:
      return retryResult.value.final_status
  }
})

const retryStatusColor = computed(() => {
  if (!retryResult.value) return 'text-text-muted'
  switch (retryResult.value.final_status) {
    case 'resolved':
      return 'text-success'
    case 'improved':
    case 'max_retries':
      return 'text-warning'
    case 'infeasible':
    case 'not_implemented':
      return 'text-danger'
    default:
      return 'text-text-muted'
  }
})

async function handleRetry() {
  if (!hasFrames.value || retryLoading.value) return
  const samples = props.telemetrySamples!

  const realFrames = samples.map((s) => ({
    t: s.t,
    phase: s.phase,
    alt: s.alt,
    speed: s.speed,
    pitch: s.pitch,
    roll: s.roll,
    yaw: s.yaw,
    g: s.g,
    q: s.q,
  }))

  const expectedFrames = samples.map((s) => ({
    t: s.t,
    phase: s.phase,
    altitude: s.alt * 1.05,
    speed: s.speed * 1.05,
    pitch: 90,
    roll: 0,
    yaw: 0,
    g: 1,
    q: 0,
  }))

  retryLoading.value = true
  retryResult.value = null
  retryError.value = null

  try {
    retryResult.value = await retryDesign({
      real_frames: realFrames,
      expected_frames: expectedFrames,
    })
  } catch (err: unknown) {
    const msg = err instanceof Error ? err.message : t('crashSummary.retryFailed')
    retryError.value = msg
  } finally {
    retryLoading.value = false
  }
}

// Human-readable formatter helpers. ``fmtCompact`` already handles NaN
// by returning "—" so the panel never shows a broken value.
const apogeeKm = computed(() => fmtCompact(props.stats.apogeeM / 1000, 2, ' km'))
const maxMach  = computed(() => props.stats.maxMach.toFixed(2))
const maxQKpa  = computed(() => fmtCompact(props.stats.maxDynamicPressurePa / 1000, 1, ' kPa'))
const maxG     = computed(() => props.stats.maxGLoad.toFixed(2) + ' g')
const flightT  = computed(() => props.stats.flightTimeSec.toFixed(1) + ' s')
const impactSpeed = computed(() => props.event.impactSpeedMs.toFixed(0) + ' m/s')
const impactPhase = computed(() => flightPhaseLabel(props.event.phase))

// J-CINEMA.4.3 (F-EXPERT-10) — severity-aware header. The old panel always
// said "impact" + red; the kind now drives the title + icon tint so a
// parachute touchdown isn't framed as a crash and a CATO reads as such.
const CRASH_KIND_META = computed<
  Record<CrashEvent['kind'], { title: string; ring: string }>
>(() => ({
  nominal_landing:   { title: t('crashSummary.kindNominal'),       ring: 'bg-success/[0.14] text-success' },
  hard_landing:      { title: t('crashSummary.kindHard'),          ring: 'bg-warning/[0.14] text-warning' },
  high_speed_impact: { title: t('crashSummary.kindHighSpeed'),     ring: 'bg-orange-400/[0.14] text-orange-400' },
  catastrophic:      { title: t('crashSummary.kindCatastrophic'),  ring: 'bg-danger/[0.14] text-danger' },
}))
const crashKindMeta = computed(
  () => CRASH_KIND_META.value[props.event.kind] ?? CRASH_KIND_META.value.catastrophic,
)
const impactDownVel = computed(() => props.event.impactVelDownMs.toFixed(0) + ' m/s')
</script>

<template>
  <div
    class="pointer-events-auto absolute inset-0 z-30 flex items-center justify-center bg-black/55 backdrop-blur-[2px]"
    role="dialog"
    aria-labelledby="crash-panel-title"
    data-testid="crash-summary-panel"
  >
    <div
      class="relative w-[min(480px,92%)] rounded-xl border border-danger/40 bg-graphite/95 p-6 shadow-[0_24px_72px_rgba(0,0,0,0.5)]"
    >
      <button
        class="absolute right-3 top-3 rounded-full p-1 text-text-muted transition-colors hover:bg-graphite-surface hover:text-text-primary"
        :aria-label="t('crashSummary.dismiss')"
        @click="emit('dismiss')"
      >
        <X :size="14" :stroke-width="1.8" />
      </button>

      <!-- Header ──────────────────────────────────────────────── -->
      <div class="mb-5 flex items-center gap-3">
        <div
          :class="['grid h-10 w-10 place-items-center rounded-full', crashKindMeta.ring]"
          data-testid="crash-kind-icon"
        >
          <Target :size="18" :stroke-width="1.8" />
        </div>
        <div>
          <h3
            id="crash-panel-title"
            class="font-display text-lg font-light tracking-tight text-text-primary"
          >
            {{ crashKindMeta.title }}
          </h3>
          <p class="text-2xs text-text-muted" :data-crash-kind="event.kind">
            T+ {{ event.timeSec.toFixed(1) }} s
            · {{ impactPhase }}
            · {{ impactDownVel }} {{ t('crashSummary.descent') }}
          </p>
        </div>
      </div>

      <!-- Peak KPI grid ──────────────────────────────────────── -->
      <dl class="grid grid-cols-2 gap-4 rounded-lg border border-line bg-graphite-deeper/60 p-4">
        <div>
          <dt class="flex items-center gap-1.5 text-2xs text-text-muted">
            <Mountain :size="11" :stroke-width="1.6" />
            <span>{{ t('crashSummary.apogee') }}</span>
          </dt>
          <dd
            class="font-display text-lg font-light tabular-nums text-text-primary"
            data-testid="crash-stat-apogee"
          >
            {{ apogeeKm }}
          </dd>
        </div>
        <div>
          <dt class="flex items-center gap-1.5 text-2xs text-text-muted">
            <Wind :size="11" :stroke-width="1.6" />
            <span>{{ t('crashSummary.maxQ') }}</span>
          </dt>
          <dd
            class="font-display text-lg font-light tabular-nums text-text-primary"
            data-testid="crash-stat-maxq"
          >
            {{ maxQKpa }}
          </dd>
        </div>
        <div>
          <dt class="flex items-center gap-1.5 text-2xs text-text-muted">
            <Gauge :size="11" :stroke-width="1.6" />
            <span>{{ t('crashSummary.maxMach') }}</span>
          </dt>
          <dd
            class="font-display text-lg font-light tabular-nums text-text-primary"
            data-testid="crash-stat-maxmach"
          >
            {{ maxMach }}
          </dd>
        </div>
        <div>
          <dt class="flex items-center gap-1.5 text-2xs text-text-muted">
            <Activity :size="11" :stroke-width="1.6" />
            <span>{{ t('crashSummary.peakG') }}</span>
          </dt>
          <dd
            class="font-display text-lg font-light tabular-nums text-text-primary"
            data-testid="crash-stat-maxg"
          >
            {{ maxG }}
          </dd>
        </div>
        <div>
          <dt class="flex items-center gap-1.5 text-2xs text-text-muted">
            <Timer :size="11" :stroke-width="1.6" />
            <span>{{ t('crashSummary.flightTime') }}</span>
          </dt>
          <dd
            class="font-display text-lg font-light tabular-nums text-text-primary"
            data-testid="crash-stat-flight-time"
          >
            {{ flightT }}
          </dd>
        </div>
        <div>
          <dt class="flex items-center gap-1.5 text-2xs text-danger/90">
            <Target :size="11" :stroke-width="1.6" />
            <span>{{ t('crashSummary.impact') }}</span>
          </dt>
          <dd
            class="font-display text-lg font-light tabular-nums text-danger"
            data-testid="crash-stat-impact"
          >
            {{ impactSpeed }}
          </dd>
        </div>
      </dl>

      <!-- Actions ─────────────────────────────────────────────── -->
      <div class="mt-5 flex items-center gap-2">
        <button
          class="flex flex-1 items-center justify-center gap-2 rounded-md bg-accent px-4 py-2 text-2xs font-medium text-graphite-deeper transition-shadow hover:shadow-[0_4px_18px_rgba(79,184,214,0.30)]"
          data-testid="crash-save-btn"
          @click="emit('save')"
        >
          <Save :size="12" :stroke-width="1.8" />
          <span>{{ t('crashSummary.saveFlight') }}</span>
        </button>
        <button
          class="flex flex-1 items-center justify-center gap-2 rounded-md border border-line bg-graphite-deeper/70 px-4 py-2 text-2xs text-text-secondary transition-colors hover:border-text-muted hover:text-text-primary"
          data-testid="crash-replay-btn"
          @click="emit('replay')"
        >
          <RotateCcw :size="12" :stroke-width="1.8" />
          <span>{{ t('crashSummary.replay') }}</span>
        </button>
      </div>

      <!-- Retry with Suggested Fix (R9.3.3) ──────────────────── -->
      <div class="mt-3 space-y-2">
        <button
          class="flex w-full items-center justify-center gap-2 rounded-md border border-warning/40 bg-warning/[0.08] px-4 py-2 text-2xs font-medium text-warning transition-colors hover:bg-warning/[0.14] disabled:cursor-not-allowed disabled:opacity-40"
          data-testid="crash-retry-btn"
          :disabled="!hasFrames || retryLoading"
          @click="handleRetry"
        >
          <RefreshCw
            :size="12"
            :stroke-width="1.8"
            :class="{ 'animate-spin': retryLoading }"
          />
          <span>{{ retryLoading ? t('crashSummary.retrying') : t('crashSummary.retryFix') }}</span>
        </button>

        <div
          v-if="retryResult"
          class="rounded-md border border-line bg-graphite-deeper/60 p-3 text-2xs"
          data-testid="crash-retry-result"
        >
          <p class="font-medium" :class="retryStatusColor">
            {{ retryStatusLabel }}
          </p>
          <p v-if="retryResult.original_root_cause !== 'none'" class="mt-1 text-text-muted">
            {{ t('crashSummary.rootCause', { x: retryResult.original_root_cause }) }}
          </p>
          <p
            v-if="retryResult.infeasibility_recommendation"
            class="mt-1 text-text-secondary"
          >
            {{ retryResult.infeasibility_recommendation }}
          </p>
          <ul v-if="retryResult.attempts.length > 0" class="mt-2 space-y-1">
            <li
              v-for="a in retryResult.attempts"
              :key="a.attempt_number"
              class="flex items-start gap-1.5 text-text-muted"
            >
              <span class="shrink-0 tabular-nums">#{{ a.attempt_number }}</span>
              <span>{{ a.detail }}</span>
            </li>
          </ul>
        </div>

        <p
          v-if="retryError"
          class="rounded-md border border-danger/30 bg-danger/[0.06] px-3 py-2 text-2xs text-danger"
          data-testid="crash-retry-error"
        >
          {{ retryError }}
        </p>
      </div>
    </div>
  </div>
</template>
