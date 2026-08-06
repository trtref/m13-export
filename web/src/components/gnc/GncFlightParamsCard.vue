<script setup lang="ts">
/**
 * Stage 3 — GNC Flight Params Card — `J-GNC-LIVE-LAB.FLIGHT-PARAMS`.
 *
 * Re-homes the UNIQUE capabilities of the retired Page 3.6 (Live Tuning)
 * into the GNC Live Lab as an inspector card, so the GNC panel is the single
 * surface for the whole stack (operator request 2026-06-16 — "no orphan
 * page; the unique features must live in the same GNC panel").
 *
 * What moved here (the capabilities with NO equivalent in the other Live Lab
 * cards):
 *
 *   1. **Scheduler rates** — nav / control (engineering-fixed) +
 *      guidance / telemetry / health (operator-tunable) cadence. The ONLY
 *      editor for these; `RunSchedulerRatesChip` (Verify) is read-only.
 *   2. **Signed ParameterStore commits** — every row commits through
 *      `PUT /api/parameters/{id}` (Ed25519-signed, audit-first,
 *      rollback-eligible, SSE-streamed). This is the flight-certification
 *      parameter subsystem (SR-PARAM-002 audit-first, SR-PARAM-003 two-person
 *      DAL-A rule), NOT the sim-only `gnc.draft` the gain cards write to.
 *   3. **History + rollback** — the only UI onto the parameter audit chain.
 *
 * What did NOT move (deliberately — it was duplication, Rule #23): the 10
 * gain sliders (PN/APN/PID/LQR/EKF). Those are authored on the dedicated
 * Live Lab cards (`GncGuidanceCard` PN/APN, `GncControlCard` PID/LQR diag,
 * `GncNavigationCard` EKF Q/R diag) which write `gnc.draft.*` → RunRequest.
 * The live KPI re-run panel also did not move — the Live Lab flight canvas
 * already re-runs the trajectory on every edit.
 *
 * @req SR-PARAM-001 SR-PARAM-004 SR-PARAM-008 SR-PARAM-010 Rule #16 Rule #23
 */
import { computed, onBeforeUnmount, onMounted } from 'vue'
import { Activity, History, RotateCcw, Wifi, WifiOff } from 'lucide-vue-next'

import { t } from '@/i18n/useI18n'
import { signCandidate } from '@/api/parameters'
import {
  SCHEDULER_RATE_IDS,
  SchedulerRateContractError,
  schedulerRatesFromParameterStore,
} from '@/lib/schedulerRates'
import { useParametersStore } from '@/stores/useParametersStore'

withDefaults(
  defineProps<{
    /** Marks the card as the currently-focused editing surface. */
    active?: boolean
  }>(),
  { active: false },
)

interface SchedulerRateCfg {
  id: string
  slug: string
  label: string
  hint: string
  step: number
  readonly: boolean
  fmt: (v: number) => string
}

// J-PIPELINE.E2E.13.1 — scheduler-rate operator exposure. IDs are shared with
// the run builder; type/range/value/unit come from MDB through ParameterStore,
// not from a front-end default shadow (Rules #1/#3/#13).
const SCHEDULER_RATES = computed<SchedulerRateCfg[]>(() => [
  {
    id: SCHEDULER_RATE_IDS.nav_rate_hz,
    slug: 'nav_rate_hz',
    label: t('tuningBody.navRateLabel'),
    hint: t('tuningBody.navRateHint'),
    step: 0,
    readonly: true,
    fmt: (v) => v.toFixed(0),
  },
  {
    id: SCHEDULER_RATE_IDS.control_rate_hz,
    slug: 'control_rate_hz',
    label: t('tuningBody.controlRateLabel'),
    hint: t('tuningBody.controlRateHint'),
    step: 0,
    readonly: true,
    fmt: (v) => v.toFixed(0),
  },
  {
    id: SCHEDULER_RATE_IDS.guidance_rate_hz,
    slug: 'guidance_rate_hz',
    label: t('tuningBody.guidanceRateLabel'),
    hint: t('tuningBody.guidanceRateHint'),
    step: 10,
    readonly: false,
    fmt: (v) => v.toFixed(0),
  },
  {
    id: SCHEDULER_RATE_IDS.telemetry_rate_hz,
    slug: 'telemetry_rate_hz',
    label: t('tuningBody.telemetryRateLabel'),
    hint: t('tuningBody.telemetryRateHint'),
    step: 1,
    readonly: false,
    fmt: (v) => v.toFixed(0),
  },
  {
    id: SCHEDULER_RATE_IDS.health_rate_hz,
    slug: 'health_rate_hz',
    label: t('tuningBody.healthRateLabel'),
    hint: t('tuningBody.healthRateHint'),
    step: 1,
    readonly: false,
    fmt: (v) => v.toFixed(0),
  },
])

const store = useParametersStore()

const schedulerContractError = computed<string | null>(() => {
  if (!store.loaded) return null
  try {
    schedulerRatesFromParameterStore(store.get)
    return null
  } catch (error) {
    if (error instanceof SchedulerRateContractError) {
      return error.issues.join('; ')
    }
    return String(error)
  }
})

onMounted(async () => {
  await store.refresh()
  store.subscribeStream()
  void store.refreshHistory()
})

onBeforeUnmount(() => {
  store.unsubscribeStream()
})

function schedulerRateValue(s: SchedulerRateCfg): number {
  const row = store.get(s.id)
  if (row && typeof row.pendingValue === 'number') return row.pendingValue
  if (row && typeof row.value === 'number') return row.value
  throw new SchedulerRateContractError([`${s.id}: missing numeric value`])
}

function schedulerRateRange(s: SchedulerRateCfg): [number, number] {
  const range = store.get(s.id)?.range
  if (range !== null && range !== undefined && range.length === 2) {
    return range
  }
  throw new SchedulerRateContractError([`${s.id}: missing MDB range`])
}

function rowSaving(id: string): boolean {
  return store.get(id)?.saving ?? false
}

function rowError(id: string): string | null {
  return store.get(id)?.error ?? null
}

function rowDirty(id: string): boolean {
  const row = store.get(id)
  if (!row) return false
  return row.pendingValue !== row.value
}

function rowCommitted(id: string): number | null {
  const row = store.get(id)
  if (!row || typeof row.value !== 'number') return null
  return row.value
}

function stage(id: string, value: number): void {
  store.stagePending(id, value)
}

function stageSchedulerRate(s: SchedulerRateCfg, raw: string): void {
  const parsed = Number(raw)
  if (!Number.isSafeInteger(parsed)) return
  const [min, max] = schedulerRateRange(s)
  const clamped = Math.min(max, Math.max(min, parsed))
  stage(s.id, clamped)
}

async function commit(id: string): Promise<void> {
  const row = store.get(id)
  if (!row || typeof row.pendingValue !== 'number') return
  if (!rowDirty(id)) return
  try {
    // Dev-mode signing — production replaces this with the signing box flow.
    const { signature_b64 } = await signCandidate(id, row.pendingValue)
    await store.apply(id, {
      value: row.pendingValue,
      reason: 'flight params (live lab)',
      signatureB64: signature_b64,
    })
    void store.refreshHistory()
  } catch {
    /* store.apply surfaces the error into row.error; nothing to do here. */
  }
}

function revert(id: string): void {
  store.revertPending(id)
}
</script>

<template>
  <div
    class="space-y-6"
    data-rule94-surface="gnc-flight-params-card"
    data-testid="gnc-flight-params-card"
  >
    <!-- Store + stream status -->
    <header class="flex flex-wrap items-center gap-2">
      <span
        class="text-2xs tabular-nums text-text-muted"
        data-testid="flight-params-store-version"
      >
        {{ t('stage3.page36StoreVersion', { version: store.storeVersion }) }}
      </span>
      <span
        class="flex items-center gap-1 text-2xs tabular-nums"
        :class="store.streamConnected ? 'text-success' : 'text-text-muted'"
        data-testid="flight-params-stream-status"
      >
        <component
          :is="store.streamConnected ? Wifi : WifiOff"
          :size="11"
          :stroke-width="1.6"
        />
        <span>{{ store.streamConnected ? t('stage3.page36Live') : t('stage3.page36Offline') }}</span>
      </span>
      <span
        v-if="store.flightMode"
        class="rounded-full border border-warning/30 bg-warning/[0.08] px-2 py-0.5 text-2xs text-warning"
        data-testid="flight-params-flight-badge"
      >
        FLIGHT
      </span>
    </header>

    <!-- Fetch failure -->
    <div
      v-if="store.initError"
      class="rounded border border-error/30 bg-error/[0.08] p-3 text-xs text-error"
      data-testid="flight-params-init-error"
    >
      {{ t('tuningBody.catalogFailed', { err: store.initError }) }}
    </div>

    <!-- ── Scheduler rates ──────────────────────────────────────────── -->
    <section
      v-if="store.loaded"
      class="space-y-3"
      data-testid="scheduler-rate-section"
    >
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="flex items-center gap-2 text-2xs text-text-muted">
          <Activity
            :size="11"
            :stroke-width="1.6"
          />
          <span>{{ t('tuningBody.schedulerRates') }}</span>
        </div>
        <span class="rounded-sm border border-line px-1.5 py-0.5 text-[10px] text-text-muted">
          {{ t('tuningBody.expertAudience') }}
        </span>
      </div>
      <div
        v-if="schedulerContractError"
        class="rounded border border-error/30 bg-error/[0.08] p-3 text-xs text-error"
        data-testid="scheduler-rate-contract-error"
        role="alert"
      >
        {{ t('tuningBody.schedulerContractError', { detail: schedulerContractError }) }}
      </div>
      <ul
        v-else
        class="space-y-3"
      >
        <li
          v-for="s in SCHEDULER_RATES"
          :key="s.id"
          :data-testid="`scheduler-rate-row-${s.slug}`"
          class="grid grid-cols-12 items-center gap-3 rounded-md border border-line bg-graphite-surface/30 px-4 py-2.5"
        >
          <div class="col-span-12 space-y-0.5 md:col-span-5">
            <div class="flex flex-wrap items-center gap-2">
              <div
                :id="`scheduler-rate-${s.slug}-label`"
                class="font-display text-sm font-medium text-text-primary"
              >
                {{ s.label }}
              </div>
              <span
                v-if="s.readonly"
                class="rounded-sm border border-line px-1.5 py-0.5 text-[10px] text-text-muted"
                :data-testid="`scheduler-rate-fixed-${s.slug}`"
              >
                {{ t('tuningBody.engineeringFixed') }}
              </span>
              <span
                v-else
                class="rounded-sm border border-accent/30 bg-accent/[0.08] px-1.5 py-0.5 text-[10px] text-accent"
                :data-testid="`scheduler-rate-expert-${s.slug}`"
              >
                {{ t('tuningBody.expertAudience') }}
              </span>
            </div>
            <div class="text-2xs text-text-muted">
              {{ s.hint }}
            </div>
          </div>

          <div
            v-if="s.readonly"
            class="col-span-12 flex items-baseline justify-between gap-3 md:col-span-7"
            :aria-labelledby="`scheduler-rate-${s.slug}-label`"
          >
            <span class="text-2xs text-text-muted">
              {{ t('tuningBody.schedulerEnvelope', { min: s.fmt(schedulerRateRange(s)[0]), max: s.fmt(schedulerRateRange(s)[1]) }) }}
            </span>
            <output
              class="font-mono text-lg tabular-nums text-text-primary"
              :data-testid="`scheduler-rate-value-${s.slug}`"
            >
              {{ s.fmt(schedulerRateValue(s)) }} Hz
            </output>
          </div>

          <input
            v-else
            :id="`scheduler-rate-${s.slug}-number`"
            type="number"
            :data-testid="`scheduler-rate-input-${s.slug}`"
            :aria-labelledby="`scheduler-rate-${s.slug}-label`"
            :aria-label="t('tuningBody.schedulerRateAria', { label: s.label, hint: s.hint, min: s.fmt(schedulerRateRange(s)[0]), max: s.fmt(schedulerRateRange(s)[1]) })"
            :min="schedulerRateRange(s)[0]"
            :max="schedulerRateRange(s)[1]"
            :step="s.step"
            :value="schedulerRateValue(s)"
            :disabled="rowSaving(s.id)"
            :aria-invalid="rowError(s.id) ? true : undefined"
            :aria-errormessage="rowError(s.id) ? `scheduler-rate-error-${s.slug}` : undefined"
            class="col-span-8 border-0 border-b border-line bg-transparent px-0 py-0.5 text-right font-mono text-sm tabular-nums text-text-primary focus:border-accent focus:outline-none focus:ring-0 disabled:opacity-40 md:col-span-5"
            @input="stageSchedulerRate(s, ($event.target as HTMLInputElement).value)"
            @change="commit(s.id)"
          >

          <div class="col-span-4 flex items-center justify-end gap-2 text-[10px] md:col-span-2">
            <span
              v-if="rowSaving(s.id)"
              :data-testid="`scheduler-rate-status-${s.slug}`"
              class="text-text-muted"
            >
              {{ t('tuningBody.saving') }}
            </span>
            <button
              v-else-if="!s.readonly && rowDirty(s.id)"
              type="button"
              :data-testid="`scheduler-rate-revert-${s.slug}`"
              class="text-text-muted hover:text-text-primary"
              @click="revert(s.id)"
            >
              {{ t('tuningBody.revert') }}
            </button>
            <span
              v-else-if="rowCommitted(s.id) !== null"
              :data-testid="`scheduler-rate-version-${s.slug}`"
              class="tabular-nums text-text-muted"
            >
              v{{ store.get(s.id)!.version }}
            </span>
          </div>

          <div
            v-if="rowError(s.id)"
            :data-testid="`scheduler-rate-error-${s.slug}`"
            class="col-span-12 text-[10px] text-error"
            role="alert"
          >
            {{ rowError(s.id) }}
          </div>
        </li>
      </ul>
    </section>

    <!-- ── History + rollback ─────────────────────────────────────────── -->
    <section
      v-if="store.loaded"
      class="space-y-3 border-t border-line pt-6"
      data-testid="history-section"
    >
      <div class="flex items-center justify-between">
        <div class="flex items-center gap-2 text-2xs text-text-muted">
          <History
            :size="11"
            :stroke-width="1.6"
          />
          <span>{{ t('tuningBody.recentEdits', { n: store.history.length }) }}</span>
        </div>
        <button
          type="button"
          class="text-2xs text-text-muted hover:text-text-primary"
          data-testid="refresh-history"
          @click="store.refreshHistory()"
        >
          {{ t('tuningBody.refresh') }}
        </button>
      </div>
      <ul
        v-if="store.history.length > 0"
        class="space-y-1 text-xs"
      >
        <li
          v-for="h in store.history.slice(0, 10)"
          :key="h.store_version"
          class="grid grid-cols-12 items-center gap-2 rounded border border-line bg-graphite-surface/20 px-3 py-1.5 font-mono tabular-nums"
        >
          <span class="col-span-1 text-text-muted">v{{ h.store_version }}</span>
          <span class="col-span-3 truncate text-text-primary">{{ h.param_id }}</span>
          <span class="col-span-3 text-text-muted">
            {{ h.old_value === null ? '—' : String(h.old_value) }}
            →
            {{ String(h.new_value) }}
          </span>
          <span class="col-span-3 truncate text-text-muted">{{ h.author }}</span>
          <button
            type="button"
            class="col-span-2 text-right text-text-muted hover:text-error"
            :data-testid="`rollback-${h.store_version}`"
            @click="store.rollback(h.store_version - 1, `rollback from v${h.store_version}`)"
          >
            <RotateCcw
              :size="11"
              :stroke-width="1.6"
              class="inline"
            />
            {{ t('tuningBody.rollback') }}
          </button>
        </li>
      </ul>
      <div
        v-else
        class="text-2xs text-text-muted"
        data-testid="history-empty"
      >
        {{ t('tuningBody.noEdits') }}
      </div>
    </section>
  </div>
</template>
