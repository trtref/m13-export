<script setup lang="ts">
/**
 * GcsPreflightView — historical pre-flight checklist evidence.
 *
 * J-17.1: the checklist is **server-authoritative**. We fetch the
 * canonical 22-item schema from ``GET /api/gcs/checklist/items`` on
 * mount instead of hard-coding the list — adding or renaming items is
 * a backend-only change. Phase 0B keeps this surface read-only: the
 * contained v2 release chain cannot promote, arm, or launch a flight.
 */
import { computed, onMounted, ref } from "vue";
import { RouterLink, useRoute } from "vue-router";
import {
  Loader2,
  LockKeyhole,
} from 'lucide-vue-next'
import { useFlightStore } from '@/stores/useFlightStore'
import * as gcsApi from '@/api/gcs'
import type { ChecklistItemSpec } from '@/api/gcs'
import { t } from '@/i18n/useI18n'

type ItemStatus = 'pending' | 'green' | 'yellow' | 'red'

// Display labels for the four canonical categories. The order here
// matches the registry's presentation order; if the server adds a new
// category we'd add it to ``CATEGORY_LABEL`` and the missing-key
// fallback in ``itemsByCategory`` keeps the page rendering instead of
// crashing.
const CATEGORY_LABEL: Record<ChecklistItemSpec['category'], string> = {
  vehicle: 'Vehicle',
  mission: 'Mission',
  avionics: 'Avionics',
  range: 'Range & Comms',
}

const route = useRoute()
const flight = useFlightStore()

const flightId = computed(() => String(route.params.flightId ?? ''))

const loading = ref(true)

onMounted(async () => {
  if (!flightId.value) return
  // Fetch detail + canonical schema in parallel — preflight is a quiet
  // form (no WS), so two HTTP roundtrips is still cheap. The schema
  // call is module-cached in the store so subsequent navigations
  // short-circuit.
  try {
    const [detail] = await Promise.all([
      gcsApi.getFlight(flightId.value),
      flight.loadChecklistSchema(),
    ])
    flight.detail = detail
  } finally {
    loading.value = false
  }
})

// Effective items list — falls back to an empty array while the
// schema loads so the v-for never iterates ``undefined``.
const items = computed<ChecklistItemSpec[]>(
  () => flight.checklistSchema?.items ?? [],
)

// Build a `id → status` map from the server detail (or default to pending).
const itemStatus = computed<Record<string, ItemStatus>>(() => {
  const map: Record<string, ItemStatus> = {}
  for (const item of items.value) map[item.id] = 'pending'
  for (const entry of flight.detail?.checklist ?? []) {
    map[entry.item] = entry.status as ItemStatus
  }
  return map
})

// Items grouped for the UI; we keep an array of ``[category, items]``
// pairs rather than an object so the iteration order is deterministic
// (categories appear in the canonical order the server returns).
const itemsByCategory = computed(() => {
  const cats = flight.checklistSchema?.categories ?? []
  return cats.map((category) => ({
    category,
    label: CATEGORY_LABEL[category] ?? category,
    items: items.value.filter((i) => i.category === category),
  })).filter((g) => g.items.length > 0)
})

const greenCount = computed(
  () => items.value.filter((i) => itemStatus.value[i.id] === 'green').length,
)
const totalCount = computed(() => items.value.length)

const STATUS_BADGE: Record<ItemStatus, { color: string; bg: string; label: string }> = {
  pending: { color: 'text-text-muted', bg: 'bg-line', label: 'pending' },
  green:   { color: 'text-success',    bg: 'bg-success', label: 'go' },
  yellow:  { color: 'text-warning',    bg: 'bg-warning', label: 'caution' },
  red:     { color: 'text-danger',     bg: 'bg-danger',  label: 'no-go' },
}

</script>

<template>
  <div class="mx-auto max-w-4xl space-y-12 px-6 pb-24 pt-24">
    <!-- Loading -->
    <div v-if="loading" class="grid place-items-center py-32">
      <Loader2 :size="20" :stroke-width="1.5" class="animate-spin text-text-muted" />
    </div>

    <template v-else-if="flight.detail">
      <!-- Header -->
      <header class="space-y-3 border-b border-line pb-8">
        <div class="text-2xs text-text-muted">
          {{ t('gcs.preflight.header') }}
        </div>
        <h1
          class="font-display font-light tracking-tighter text-text-primary"
          style="font-size: clamp(1.8rem, 3.5vw, 2.5rem); letter-spacing: -0.025em;"
        >
          {{ flight.detail.missionName }}.
        </h1>
        <p class="max-w-md text-sm font-light leading-relaxed text-text-secondary">
          {{ t('gcs.containment.preflightHint') }}
        </p>
      </header>

      <section
        class="flex items-start gap-3 border border-warning/35 bg-warning/[0.05] p-4"
        role="status"
        data-testid="gcs-preflight-forward-contained"
      >
        <LockKeyhole :size="15" class="mt-0.5 shrink-0 text-warning" />
        <div>
          <div class="font-mono text-3xs uppercase tracking-[0.14em] text-warning">
            flight_execution_v2_contained
          </div>
          <h2 class="mt-2 text-sm font-medium text-text-primary">
            {{ t('gcs.containment.preflightTitle') }}
          </h2>
          <p class="mt-1 text-xs leading-relaxed text-text-secondary">
            {{ t('gcs.containment.preflightHint') }}
          </p>
        </div>
      </section>

      <!-- Progress strip -->
      <section class="flex items-center gap-4">
        <div class="flex-1">
          <div class="flex items-center justify-between text-2xs text-text-muted">
            <span>{{ t('gcs.preflight.checklist') }}</span>
            <span class="tabular-nums">{{ greenCount }} / {{ totalCount }}</span>
          </div>
          <div class="mt-2 h-1 w-full overflow-hidden rounded-full bg-line">
            <div
              class="h-full bg-success transition-[width] duration-300 ease-aerospace"
              :style="{ width: `${totalCount > 0 ? (greenCount / totalCount) * 100 : 0}%` }"
            />
          </div>
        </div>
      </section>

      <!-- Checklist — grouped by category for visual scanning. The
           outer v-for owns the ``data-testid`` hooks the Vitest specs
           assert against; renaming or removing them is a UI breakage. -->
      <section
        v-for="group in itemsByCategory"
        :key="group.category"
        class="overflow-hidden rounded-lg border border-line bg-graphite-surface/30"
        :data-testid="`preflight-group-${group.category}`"
      >
        <header class="flex items-center justify-between border-b border-line/60 bg-graphite-deeper/40 px-5 py-3">
          <span class="text-2xs text-text-muted">
            {{ group.label }}
          </span>
          <span class="font-mono text-3xs tabular-nums text-text-muted">
            {{ group.items.filter((i) => itemStatus[i.id] === 'green').length }} /
            {{ group.items.length }}
          </span>
        </header>
        <ul class="divide-y divide-line/40">
          <li
            v-for="item in group.items"
            :key="item.id"
            class="grid grid-cols-12 items-center gap-4 px-5 py-4 transition-colors hover:bg-white/[0.02]"
            :data-testid="`preflight-item-${item.id}`"
          >
            <div class="col-span-1 font-mono text-3xs tabular-nums text-text-muted">
              {{ item.id }}
            </div>
            <div class="col-span-12 sm:col-span-9">
              <div class="font-display text-md text-text-primary">{{ item.label }}</div>
              <div class="mt-0.5 text-2xs text-text-muted">{{ item.detail }}</div>
            </div>
            <div class="col-span-12 sm:col-span-2 sm:text-end">
              <span
                class="inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-2xs"
                :class="STATUS_BADGE[itemStatus[item.id]].color"
              >
                <span
                  class="h-1.5 w-1.5 rounded-full"
                  :class="STATUS_BADGE[itemStatus[item.id]].bg"
                />
                {{ STATUS_BADGE[itemStatus[item.id]].label }}
              </span>
            </div>
          </li>
        </ul>
      </section>

      <!-- Historical checklist disclosure; no promotion or live hand-off. -->
      <section
        class="border border-line bg-graphite-surface/20 p-5"
      >
        <div class="flex items-start gap-3">
          <LockKeyhole :size="15" class="mt-0.5 shrink-0 text-warning" />
          <div>
            <div class="text-xs font-medium text-text-primary">
              {{ t('gcs.containment.preflightTitle') }}
            </div>
            <p class="mt-1 max-w-2xl text-2xs leading-relaxed text-text-muted">
              {{ t('gcs.containment.preflightHint') }}
            </p>
          </div>
        </div>
      </section>
    </template>

    <!-- Not found -->
    <div
      v-else
      class="grid place-items-center py-32 text-center"
    >
      <div class="text-2xs text-text-muted">
        {{ t('common.flightNotFound') }}
      </div>
      <RouterLink
        :to="{ name: 'gcs.list' }"
        class="mt-4 rounded-full border border-line px-4 py-1.5 text-2xs text-text-secondary transition-colors hover:text-text-primary"
      >
        {{ t('common.backToFlights') }}
      </RouterLink>
    </div>
  </div>
</template>
