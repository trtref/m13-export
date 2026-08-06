<script setup lang="ts">
// SPDX-License-Identifier: Apache-2.0
// web/src/components/verify/RunStalenessBanner.vue
/**
 * Rule #73 (Run-Result Identity Binding Discipline) — SG-9 closure
 * (J-R7.RULE73.1).
 *
 * Warns the operator when the most recent run's results no longer match
 * the live vehicle draft state — i.e. they edited the vehicle (Page 1.x)
 * after the Stage 4 Run button was clicked, and the results panel they
 * are now looking at was computed for the older vehicle revision.
 *
 * Pre-J-R7.RULE73.1 there was NO such banner: the operator could hit
 * Run with mass=50, navigate to Page 1.6, change to mass=60, return to
 * Stage 4, see (mass=50) results next to a "Vehicle: 60 kg" side-panel,
 * and infer the results matched the side panel. Engineering decisions
 * got pinned to numbers the visible UI didn't represent. The SG-9
 * scenario.
 *
 * Reactivity contract (Rule #20 deterministic readers):
 *   * Mounts unconditionally; renders nothing when `isStale === false`.
 *   * `isStale` is driven by `useSimStore.runResultIsStale` — a pure
 *     computed comparing the cached run snapshot's vehicle version to
 *     the live `useVehicleStore.serverVersion`.
 *   * The "Re-run" button emits a `re-run` event; Page 4.5 wires it to
 *     the same Stage-4 Run trigger so the operator can refresh in
 *     place without navigating away.
 *
 * Mount points (J-R7.RULE73.1 + follow-ups):
 *   * Page 4.5 Review                          ← THIS SESSION (J-R7.RULE73.1)
 *   * Page 4.3 Map / Page 4.4 Cinema           ← J-R7.RULE73.2 sweep
 *   * Page 4.6 Compare (multi-scenario)        ← J-R7.RULE73.2 sweep
 *   * Page 8.x sign-off surfaces               ← J-R7.RULE73.2 sweep
 *
 * @req SR-DSN-RUN-PROVENANCE-001 Rule #73 Rule #36
 */
import { computed } from 'vue'
import { AlertTriangle, RefreshCw } from 'lucide-vue-next'
import { useSimStore } from '@/stores/useSimStore'
import { useVehicleStore } from '@/stores/useVehicleStore'
import { useI18n } from '@/i18n/useI18n'

const { t } = useI18n()

interface Props {
  /**
   * Optional custom title; defaults to the operator-facing label that
   * names the SG-9 scenario without the bug ID.
   */
  title?: string
  /**
   * Whether to show the "Re-run" button. Some surfaces (read-only
   * reports, audit views) prefer a "Reload to see updates" pure
   * informational variant. Defaults to true (Page 4.5 wires re-run).
   */
  showRerunButton?: boolean
}

const props = withDefaults(defineProps<Props>(), {
  showRerunButton: true,
})

// J-I18N.COMPONENTS wave 14 — the default title flows through `t()`
// (`runStale.title`); a parent-supplied `title` prop still overrides it
// verbatim (locale-reactive fallback, RunWarningsBanner pattern).
const effectiveTitle = computed(() => props.title ?? t('runStale.title'))

const emit = defineEmits<{
  (e: 're-run'): void
}>()

const sim = useSimStore()
const vehicle = useVehicleStore()

const isStale = computed<boolean>(() => sim.runResultIsStale)

/**
 * "Vehicle has been edited 2 times since this run." — count of revisions
 * between the snapshot's version and the live store version. Pluralised
 * + clamped to a sensible >0 minimum so the UI never says "0 times" on
 * a true-divergence row.
 */
const editsSinceRun = computed<number>(() => {
  const snap = sim.lastRunSnapshot
  if (!snap || snap.vehicleVersionAtRun == null) return 0
  const live = vehicle.serverVersion ?? snap.vehicleVersionAtRun
  return Math.max(0, live - snap.vehicleVersionAtRun)
})

const runVersionLabel = computed<string>(() => {
  const snap = sim.lastRunSnapshot
  if (!snap || snap.vehicleVersionAtRun == null) return t('runStale.earlierRevision')
  return t('runStale.revisionV', { n: snap.vehicleVersionAtRun })
})

const liveVersionLabel = computed<string>(() => {
  const live = vehicle.serverVersion
  if (live == null) return ''
  return t('runStale.nowV', { n: live })
})

// Pluralised "time(s) since" suffix (the count itself is rendered in a
// sibling <strong>; this carries the unit word + the trailing "since").
const timesSinceLabel = computed<string>(() =>
  editsSinceRun.value === 1 ? t('runStale.timeSingular') : t('runStale.timePlural'),
)

/**
 * Short "captured 47 s ago" relative label so the operator can gauge
 * whether the result is stale by seconds (likely still useful) vs
 * stale by minutes (almost certainly needs a re-run). Hidden when the
 * snapshot is younger than 2 s (the wall-clock noise floor) to avoid
 * the "captured 0 s ago" UX irritation.
 */
const ageLabel = computed<string | null>(() => {
  const snap = sim.lastRunSnapshot
  if (!snap?.capturedAt) return null
  const taken = Date.parse(snap.capturedAt)
  if (!Number.isFinite(taken)) return null
  const ageMs = Date.now() - taken
  if (ageMs < 2_000) return null
  if (ageMs < 60_000) return t('runStale.secAgo', { n: Math.round(ageMs / 1_000) })
  if (ageMs < 3_600_000) return t('runStale.minAgo', { n: Math.round(ageMs / 60_000) })
  return t('runStale.hrAgo', { n: Math.round(ageMs / 3_600_000) })
})

function onRerun(): void {
  emit('re-run')
}
</script>

<template>
  <section
    v-if="isStale"
    role="region"
    :aria-label="effectiveTitle"
    class="rounded-md border border-warning/40 bg-warning/[0.06] px-3 py-2 text-2xs text-warning"
    data-testid="run-staleness-banner"
  >
    <div class="flex items-start gap-2">
      <AlertTriangle :size="14" :stroke-width="1.6" class="mt-0.5 shrink-0" aria-hidden="true" />
      <div class="min-w-0 flex-1">
        <div class="flex items-center gap-1.5">
          <span class="font-mono text-[10px] uppercase tracking-wide opacity-80">
            rule-73
          </span>
          <span class="opacity-50" aria-hidden="true">·</span>
          <span class="text-[10px] uppercase tracking-wide opacity-80">WARN</span>
        </div>
        <div
          class="mt-1 leading-snug"
          data-testid="run-staleness-message"
        >
          {{ effectiveTitle }}. {{ t('runStale.computedFor') }}
          <strong>{{ runVersionLabel }}</strong>{{ t('runStale.editedVehicle') }}
          <strong>{{ editsSinceRun }}</strong>
          {{ timesSinceLabel }}
          ({{ liveVersionLabel }}).
          <span v-if="ageLabel" class="opacity-80"> {{ t('runStale.captured', { age: ageLabel }) }}</span>
          {{ t('runStale.rerunHint') }}
        </div>
        <button
          v-if="showRerunButton"
          type="button"
          class="mt-2 inline-flex items-center gap-1 rounded border border-warning/40 bg-warning/[0.10] px-2 py-1 text-[10px] font-medium uppercase tracking-wide text-warning hover:bg-warning/[0.15]"
          data-testid="run-staleness-rerun"
          @click="onRerun"
        >
          <RefreshCw :size="12" :stroke-width="1.6" aria-hidden="true" />
          {{ t('runStale.rerun') }}
        </button>
      </div>
    </div>
  </section>
</template>
