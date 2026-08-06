<script setup lang="ts">
// SPDX-License-Identifier: Apache-2.0
// web/src/components/verify/RunVehicleMismatchBanner.vue
/**
 * Rule #89 (Vehicle Identity Continuity Discipline) — F-EXPERT-D4 closure
 * (J-EXPERT-D4.RULE89, 2026-06-05).
 *
 * Fires when the operator has SWITCHED to a different vehicle entirely
 * (different UUID, not just a version bump on the same vehicle) between
 * the moment they hit Run and the current moment they are reading KPIs.
 *
 * Pre-fix gap chain (THE catastrophic scenario this closes):
 *
 *   1. Operator works on Vehicle A (uuid abc12345…, Qabthah1,
 *      serverVersion=3) → Run → snapshot.vehicleIdAtRun='abc12345…',
 *      snapshot.vehicleVersionAtRun=3.
 *   2. Operator opens Page 1.0 → SWITCHES to Vehicle B (uuid xyz98765…,
 *      AIM-9 Lite, serverVersion=1).
 *   3. `useVehicleStore.serverId = 'xyz98765…'`,
 *      `useVehicleStore.serverVersion = 1`.
 *   4. `runResultIsStale` evaluates `(live=1 > snap=3) === false` → the
 *      Rule #73 staleness banner DOES NOT FIRE.
 *   5. Cinema 3D mesh renders AIM-9 Lite (the new draft, reactive).
 *   6. HUD KPIs are still from Qabthah1 (the old run).
 *   7. A source-only indicator identifies the old run but does not compare
 *      it against the current `xyz98765…`.
 *   8. Operator must mentally compare 8-char UUID prefixes to notice
 *      the mismatch. They don't. They sign Qabthah1's apogee (8 km)
 *      as if it were AIM-9 Lite's (real value ~5 km).
 *
 * The closure pattern (Rule #89): a dedicated reactive predicate
 * (`useSimStore.runVehicleMismatched`) compares the TUPLE
 * `(snap.vehicleIdAtRun, useVehicleStore.serverId)` for inequality
 * (not just version-bump). When true, this banner mounts with:
 *   • RED border / background (loudest tier — louder than amber
 *     staleness because vehicle switch ⊃ version bump on the
 *     confusion-severity scale)
 *   • Both vehicle identifiers (run's + current's) shown SIDE-BY-SIDE
 *     so the operator does not have to mentally diff truncated UUIDs
 *   • An explicit «Re-run» button (this is the only operator-actionable
 *     remediation — the banner is not informational, it is a stop sign)
 *   • role="alert" + aria-live="assertive" — screen readers announce
 *     it the moment it appears (this is a higher tier than
 *     RunStalenessBanner's role="status" + aria-live="polite" because
 *     the consequence is direr)
 *
 * Mount points (the wider sweep):
 *   * Page 4.5 Review                       ← THIS SESSION
 *   * Page 4.4 Cinema                       ← THIS SESSION
 *   * Page 4.6 Compare                      ← THIS SESSION
 *   * Page 4.3 Map                          ← THIS SESSION
 *   * Page 8.x sign-off surfaces            ← wider sweep follow-up
 *
 * Cross-references:
 *   * Rule #73 (RunStaleness) — same trigger surface, different
 *     condition (version bump vs identity switch). The banners
 *     STACK if both fire (rare — staleness on Vehicle A's old
 *     run with operator now on Vehicle B that has a newer
 *     version than Vehicle A's snapshot version — bizarre but
 *     possible; both warnings are accurate so both surface).
 *   * Rule #75 (RunVehicleProvenance) — the Cinema HUD source badge
 *     identifies signed/sandbox data beside the KPIs; #89 handles the
 *     actionable vehicle-switch mismatch.
 *   * Rule #88 (Disclosure Proximity) — this banner sits at the
 *     TOP of the page (before HUD/canvas), but the Cinema HUD
 *     also gains a `mismatch-vehicle` source-tag variant inside
 *     the KPI grid card so the proximity guarantee holds for
 *     this finding too.
 *
 * @req SR-RULE89-001 Rule #89 Rule #36 Rule #73 Rule #75 Rule #85 Rule #88
 */
import { computed } from 'vue'
import { AlertOctagon, RefreshCw } from 'lucide-vue-next'
import { useSimStore } from '@/stores/useSimStore'
import { useVehicleStore } from '@/stores/useVehicleStore'
import { t } from '@/i18n/useI18n'

interface Props {
  /**
   * Optional custom title shown on the banner. Defaults to the loudest
   * operator-facing copy. Callers can override (e.g. "RUN-VEHICLE
   * MISMATCH — DO NOT SIGN") but the default already says exactly
   * what the situation is.
   */
  title?: string
}

const props = withDefaults(defineProps<Props>(), {
  title: undefined,
})

const displayTitle = computed<string>(() => props.title ?? t('runMismatch.title'))

const emit = defineEmits<{
  /**
   * Fired when the operator clicks the «Re-run» button. The parent is
   * expected to route them to Page 4.1 (or trigger startMockRun
   * directly). This banner is NOT a router — it is a signal.
   */
  (e: 're-run'): void
}>()

const sim = useSimStore()
const vehicle = useVehicleStore()

const isMismatched = computed<boolean>(() => sim.runVehicleMismatched)

/**
 * The run's vehicle id (snapshot.vehicleIdAtRun) shortened for display.
 * Full id stays in DOM via title= attribute so a copy-paste debug
 * session can still recover it.
 */
const runVehicleIdShort = computed<string>(() => {
  const id = sim.lastRunSnapshot?.vehicleIdAtRun ?? ''
  return id.length > 8 ? `${id.slice(0, 8)}…` : id
})
const runVehicleIdFull = computed<string>(
  () => sim.lastRunSnapshot?.vehicleIdAtRun ?? '',
)

/**
 * The currently-open vehicle's id (the one the wizard is editing).
 * Shortened the same way for visual parity.
 */
const currentVehicleIdShort = computed<string>(() => {
  const id = vehicle.serverId ?? ''
  return id.length > 8 ? `${id.slice(0, 8)}…` : id
})
const currentVehicleIdFull = computed<string>(() => vehicle.serverId ?? '')

/**
 * The currently-open vehicle's display name (e.g. "AIM-9 Lite") if the
 * draft carries one. Used to make the mismatch concrete — "you've
 * switched to AIM-9 Lite, KPIs are for a different rocket" reads
 * stronger than "your vehicle id is xyz98765 but the run is for
 * abc12345".
 */
const currentVehicleName = computed<string | null>(() => {
  const name = vehicle.draft?.name?.trim()
  return name && name.length > 0 ? name : null
})

function onRerunClick(): void {
  emit('re-run')
}
</script>

<template>
  <section
    v-if="isMismatched"
    role="alert"
    aria-live="assertive"
    :aria-label="displayTitle"
    class="rounded-md border-2 border-red-600/60 bg-red-950/40 px-3 py-2.5 text-2xs text-red-100 shadow-md ring-1 ring-red-500/20"
    data-testid="run-vehicle-mismatch-banner"
    data-rule-89-mismatch
  >
    <div class="flex items-start gap-2">
      <AlertOctagon
        :size="16"
        :stroke-width="2"
        class="mt-0.5 shrink-0 text-red-300"
        aria-hidden="true"
      />
      <div class="min-w-0 flex-1 space-y-1.5">
        <div class="flex items-center gap-1.5">
          <span class="font-mono text-[10px] uppercase tracking-wide text-red-300/90">
            rule-89
          </span>
          <span class="opacity-40" aria-hidden="true">·</span>
          <span class="text-[10px] uppercase tracking-wide font-bold text-red-200">
            CRITICAL
          </span>
        </div>
        <div
          class="font-semibold text-red-50 leading-snug"
          data-testid="run-vehicle-mismatch-title"
        >
          {{ displayTitle }}
        </div>
        <div
          class="text-red-200/95 leading-relaxed"
          data-testid="run-vehicle-mismatch-detail"
        >
          {{ t('runMismatch.detailPre') }}
          <strong
            v-if="currentVehicleName"
            class="font-semibold text-red-50"
            data-testid="run-vehicle-mismatch-current-name"
          >
            {{ currentVehicleName }}</strong><strong
            v-else
            class="font-mono text-red-50"
          >{{ t('runMismatch.differentVehicle') }}</strong>{{ t('runMismatch.detailPost') }}
        </div>
        <div class="flex flex-wrap items-center gap-x-3 gap-y-1 pt-0.5">
          <div class="font-mono text-[10px] text-red-200/80">
            <span class="opacity-60">{{ t('runMismatch.runWasFor') }}</span>
            <code
              class="ml-1 rounded bg-red-900/40 px-1 py-0.5 text-red-100"
              :title="runVehicleIdFull"
              data-testid="run-vehicle-mismatch-run-id"
            >{{ runVehicleIdShort }}</code>
          </div>
          <span class="opacity-30" aria-hidden="true">→</span>
          <div class="font-mono text-[10px] text-red-200/80">
            <span class="opacity-60">{{ t('runMismatch.youAreEditing') }}</span>
            <code
              class="ml-1 rounded bg-red-900/40 px-1 py-0.5 text-red-100"
              :title="currentVehicleIdFull"
              data-testid="run-vehicle-mismatch-current-id"
            >{{ currentVehicleIdShort }}</code>
          </div>
        </div>
        <button
          type="button"
          class="mt-1 inline-flex items-center gap-1.5 rounded-md border border-red-400/60 bg-red-900/40 px-2.5 py-1 text-[10px] font-medium text-red-50 transition-colors hover:bg-red-800/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-red-300/60"
          data-testid="run-vehicle-mismatch-rerun"
          @click="onRerunClick"
        >
          <RefreshCw :size="11" :stroke-width="2" aria-hidden="true" />
          {{ t('runMismatch.rerunFor', { name: currentVehicleName ?? t('runMismatch.currentVehicle') }) }}
        </button>
      </div>
    </div>
  </section>
</template>
