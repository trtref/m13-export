<script setup lang="ts">
/**
 * CompareRocketsView — side-by-side rocket comparison page (`/compare`).
 *
 * Shows 2–4 rockets' specs in a grouped table with 3D thumbnails.
 *
 * Data flow (Backend-First — Rule #1):
 *   - Parse `?rockets=id1,id2,...` from query params on mount.
 *   - For each id: `fetchProductCard(id)` → `ProductCard` for specs.
 *   - For each id: `fetchRocketSpec(id)` → `RocketSpec` for 3D thumbnail.
 *   - "Add rocket" dropdown: `fetchRockets()` → catalog list.
 *   - URL updates reactively via `router.replace`.
 *   - PDF download: `GET /api/rockets/compare.pdf?ids=...` (server-rendered).
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import RocketComposer from '@/components/RocketComposer.vue'
import { t } from '@/i18n/useI18n'
import {
  fetchProductCard,
  type ProductCard,
  type SpecGroup,
} from '@/api/rocketProduct'
import {
  fetchRockets,
  fetchRocketSpec,
  type RocketSummary,
} from '@/api/rockets'
import type { RocketSpec } from '@/types/rocket'
import { api } from '@/api/client'

const route = useRoute()
const router = useRouter()

const MAX_ROCKETS = 4

// ── Reactive state ────────────────────────────────────────────────────
const selectedIds = ref<string[]>([])
const cards = ref<Record<string, ProductCard>>({})
const specs = ref<Record<string, RocketSpec>>({})
const allRockets = ref<RocketSummary[]>([])
const loading = ref(true)
const dropdownOpen = ref(false)

// ── Query-param parsing ───────────────────────────────────────────────
function parseQueryIds(): string[] {
  const raw = route.query.rockets
  if (!raw || typeof raw !== 'string') return []
  return raw.split(',').filter(Boolean).slice(0, MAX_ROCKETS)
}

function syncUrl(): void {
  const rockets = selectedIds.value.join(',')
  router.replace({ query: rockets ? { rockets } : {} })
}

// ── Add / Remove ──────────────────────────────────────────────────────
async function addRocket(id: string): Promise<void> {
  if (selectedIds.value.length >= MAX_ROCKETS) return
  if (selectedIds.value.includes(id)) return
  selectedIds.value = [...selectedIds.value, id]
  dropdownOpen.value = false
  syncUrl()
  await loadRocket(id)
}

function removeRocket(id: string): void {
  selectedIds.value = selectedIds.value.filter(i => i !== id)
  delete cards.value[id]
  delete specs.value[id]
  syncUrl()
}

async function loadRocket(id: string): Promise<void> {
  try {
    const [card, spec] = await Promise.all([
      fetchProductCard(id),
      fetchRocketSpec(id),
    ])
    cards.value[id] = card
    specs.value[id] = spec
  } catch {
    // partial load — rocket column stays empty
  }
}

// ── Spec table logic ──────────────────────────────────────────────────
const GROUP_ORDER: SpecGroup[] = [
  'geometry', 'mass', 'propulsion', 'performance', 'envelope', 'guidance',
]
const GROUP_LABELS: Record<SpecGroup, string> = {
  geometry: 'Geometry',
  mass: 'Mass',
  propulsion: 'Propulsion',
  performance: 'Performance',
  envelope: 'Operating Envelope',
  guidance: 'Guidance',
}

const tableGroups = computed(() => {
  const result: { group: SpecGroup; title: string; labels: string[] }[] = []
  const seen = new Set<string>()
  for (const group of GROUP_ORDER) {
    const labels: string[] = []
    for (const id of selectedIds.value) {
      const card = cards.value[id]
      if (!card) continue
      for (const row of card.technical_specs) {
        if (row.group === group && !seen.has(row.label)) {
          seen.add(row.label)
          labels.push(row.label)
        }
      }
    }
    if (labels.length > 0) {
      result.push({ group, title: GROUP_LABELS[group], labels })
    }
  }
  return result
})

function getSpecValue(rocketId: string, label: string): string {
  const card = cards.value[rocketId]
  if (!card) return '—'
  const row = card.technical_specs.find(r => r.label === label)
  return row?.value ?? '—'
}

function slugify(s: string): string {
  return s.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '')
}

// ── Best-value highlighting ───────────────────────────────────────────
const LOWER_IS_BETTER_KEYWORDS = ['cep', 'drag', 'weight']

function parseNumeric(val: string): number | null {
  if (val === '—') return null
  const m = val.match(/([\d.]+)/)
  return m ? parseFloat(m[1]) : null
}

function isBestValue(rocketId: string, label: string): boolean {
  if (selectedIds.value.length < 2) return false
  const entries = selectedIds.value
    .map(id => ({ id, num: parseNumeric(getSpecValue(id, label)) }))
    .filter((v): v is { id: string; num: number } => v.num !== null)
  if (entries.length < 2) return false

  const lowerBetter = LOWER_IS_BETTER_KEYWORDS.some(k =>
    label.toLowerCase().includes(k),
  )
  const bestVal = lowerBetter
    ? Math.min(...entries.map(e => e.num))
    : Math.max(...entries.map(e => e.num))
  const winners = entries.filter(e => e.num === bestVal)
  return winners.length === 1 && winners[0].id === rocketId
}

// ── Compare PDF URL ───────────────────────────────────────────────────
const comparePdfHref = computed(() => {
  const base = (api.defaults.baseURL ?? '/api').replace(/\/+$/, '')
  return `${base}/rockets/compare.pdf?ids=${selectedIds.value.map(encodeURIComponent).join(',')}`
})

// ── Dropdown ──────────────────────────────────────────────────────────
const availableRockets = computed(() =>
  allRockets.value.filter(r => !selectedIds.value.includes(r.id)),
)

function toggleDropdown(): void {
  if (selectedIds.value.length >= MAX_ROCKETS) return
  dropdownOpen.value = !dropdownOpen.value
}

// ── Lifecycle ─────────────────────────────────────────────────────────
onMounted(async () => {
  loading.value = true
  const ids = parseQueryIds()
  selectedIds.value = ids
  try {
    const [rocketList] = await Promise.all([
      fetchRockets().catch((): RocketSummary[] => []),
      Promise.all(ids.map(id => loadRocket(id))),
    ])
    allRockets.value = rocketList
  } finally {
    loading.value = false
  }
})
</script>

<template>
  <div
    data-testid="compare-rockets-page"
    class="min-h-screen bg-graphite-deeper text-text-primary"
  >
    <!-- ═══════════════════════════════════════════════════════════════
         HEADER — title + add-rocket dropdown
         ═══════════════════════════════════════════════════════════ -->
    <header
      class="flex items-center justify-between border-b border-line px-6 py-4"
    >
      <div>
        <h1 class="font-display text-2xl font-light tracking-tight">
          {{ t('compare.title') }}
        </h1>
        <div
          v-if="selectedIds.length > 0"
          class="mt-0.5 text-2xs text-text-muted"
        >
          {{ t('compare.slotsUsed', { used: selectedIds.length, max: MAX_ROCKETS }) }}
        </div>
      </div>
      <div class="relative">
        <button
          data-testid="compare-add-rocket"
          type="button"
          class="rounded-md border px-4 py-2 text-2xs transition"
          :class="
            selectedIds.length >= MAX_ROCKETS
              ? 'cursor-not-allowed border-line/50 text-text-muted/50'
              : 'border-line bg-graphite-surface/40 text-text-secondary hover:border-accent hover:text-accent'
          "
          :disabled="selectedIds.length >= MAX_ROCKETS"
          @click="toggleDropdown"
        >
          {{ t('compare.addRocket') }}
        </button>
        <div
          v-if="dropdownOpen"
          class="absolute right-0 z-20 mt-1 max-h-72 w-72 overflow-y-auto rounded-md border border-line bg-graphite-surface shadow-lg"
        >
          <button
            v-for="r in availableRockets"
            :key="r.id"
            type="button"
            class="block w-full px-4 py-2.5 text-left text-sm text-text-secondary transition hover:bg-accent/10 hover:text-accent"
            @click="addRocket(r.id)"
          >
            <div class="font-medium">{{ r.display_name }}</div>
            <div class="text-2xs text-text-muted">{{ r.id }}</div>
          </button>
          <div
            v-if="availableRockets.length === 0"
            class="px-4 py-3 text-2xs text-text-muted"
          >
            {{ t('compare.noMoreRockets') }}
          </div>
        </div>
      </div>
    </header>

    <!-- Loading state -->
    <div
      v-if="loading"
      class="grid h-96 place-items-center"
    >
      <div class="font-mono text-2xs text-text-muted">
        {{ t('compare.loading') }}
      </div>
    </div>

    <!-- Empty state -->
    <div
      v-else-if="selectedIds.length === 0"
      class="grid h-96 place-items-center"
    >
      <div class="text-center">
        <div class="font-display text-lg text-text-muted">
          {{ t('compare.noneSelected') }}
        </div>
        <div class="mt-2 text-sm text-text-secondary">
          {{ t('compare.noneHint') }}
          <code class="rounded bg-graphite-surface/50 px-1.5 py-0.5 text-2xs text-accent">
            ?rockets=aim9_lite,meteor_lite
          </code>
        </div>
      </div>
    </div>

    <!-- ═══════════════════════════════════════════════════════════════
         MAIN COMPARISON — 3D thumbnails + spec table
         ═══════════════════════════════════════════════════════════ -->
    <div v-else class="overflow-x-auto">
      <!-- 3D thumbnails row -->
      <div class="flex border-b border-line">
        <!-- Label column spacer -->
        <div class="w-44 shrink-0 border-r border-line" />

        <!-- One 3D pane per selected rocket -->
        <div
          v-for="id in selectedIds"
          :key="`3d-${id}`"
          class="relative flex-1 border-r border-line"
          style="min-width: 200px;"
        >
          <div
            :data-testid="`compare-3d-${id}`"
            class="h-52"
            style="background: radial-gradient(ellipse at 50% 60%, #0c1117 0%, #050608 70%);"
          >
            <RocketComposer
              :spec="specs[id] ?? null"
              :interactive="false"
              :bloom="false"
              :auto-fit="true"
            />
          </div>
          <div class="flex items-center justify-between border-t border-line/50 px-3 py-2.5">
            <div>
              <div class="font-display text-sm font-medium">
                {{ cards[id]?.display_name ?? id }}
              </div>
              <div
                v-if="cards[id]?.family"
                class="text-2xs uppercase tracking-wider text-text-muted"
              >
                {{ cards[id]?.family }}
              </div>
            </div>
            <button
              type="button"
              class="rounded px-1.5 py-0.5 text-2xs text-text-muted transition hover:bg-red-500/10 hover:text-red-400"
              :title="t('compare.removeTitle')"
              @click="removeRocket(id)"
            >
              ✕
            </button>
          </div>
        </div>

        <!-- Empty slots -->
        <div
          v-for="i in (MAX_ROCKETS - selectedIds.length)"
          :key="`empty-${i}`"
          class="flex flex-1 items-center justify-center border-r border-line"
          style="min-width: 200px;"
        >
          <button
            type="button"
            class="rounded-md border border-dashed border-line px-6 py-10 text-2xs text-text-muted transition hover:border-accent hover:text-accent"
            :disabled="selectedIds.length >= MAX_ROCKETS"
            @click="toggleDropdown"
          >
            {{ t('compare.addShort') }}
          </button>
        </div>
      </div>

      <!-- ═══════════════════════════════════════════════════════════
           SPEC TABLE — grouped by category, one column per rocket
           ═══════════════════════════════════════════════════════ -->
      <table
        data-testid="compare-table"
        class="w-full border-collapse"
      >
        <template v-for="section in tableGroups" :key="section.group">
          <!-- Group header -->
          <tr>
            <td
              :colspan="selectedIds.length + 1 + (MAX_ROCKETS - selectedIds.length)"
              class="border-b border-line bg-graphite-surface/20 px-4 py-2 text-2xs uppercase tracking-wider text-accent"
            >
              {{ section.title }}
            </td>
          </tr>

          <!-- Spec rows -->
          <tr
            v-for="label in section.labels"
            :key="label"
            :data-testid="`compare-row-${slugify(label)}`"
            class="border-b border-line/30 transition hover:bg-graphite-surface/10"
          >
            <td class="w-44 shrink-0 px-4 py-2 text-sm text-text-muted">
              {{ label }}
            </td>
            <td
              v-for="id in selectedIds"
              :key="id"
              :data-testid="`compare-cell-${id}-${slugify(label)}`"
              class="px-4 py-2 font-mono text-sm"
              :class="
                isBestValue(id, label)
                  ? 'text-accent font-medium'
                  : 'text-text-primary'
              "
            >
              {{ getSpecValue(id, label) }}
            </td>
            <td
              v-for="i in (MAX_ROCKETS - selectedIds.length)"
              :key="`pad-${i}`"
              class="px-4 py-2"
            />
          </tr>
        </template>
      </table>
    </div>

    <!-- ═══════════════════════════════════════════════════════════════
         FOOTER — download PDF + library link
         ═══════════════════════════════════════════════════════════ -->
    <div
      v-if="selectedIds.length > 0 && !loading"
      class="flex gap-3 border-t border-line px-6 py-4"
    >
      <a
        data-testid="compare-download-pdf"
        :href="comparePdfHref"
        target="_blank"
        rel="noopener"
        class="rounded-md border border-accent bg-accent/10 px-6 py-3 text-center text-sm font-medium text-accent transition hover:bg-accent/20"
      >
        {{ t('compare.downloadPdf') }}
      </a>
      <button
        data-testid="compare-open-library"
        type="button"
        class="rounded-md border border-line bg-graphite-surface/50 px-6 py-3 text-sm font-medium text-text-primary transition hover:border-accent hover:text-accent"
        @click="router.push('/library')"
      >
        {{ t('compare.openInLibrary') }}
      </button>
    </div>
  </div>
</template>
