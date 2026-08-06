<script setup lang="ts">
/**
 * MDB Browser (J-R3.15.9) — first UI consumer of the Mission Database.
 *
 * Browses the read-only catalog exposed at `/api/mdb/*`:
 *   • Parameters (46) — by category + DAL
 *   • Commands   ( 5) — by DAL
 *   • Algorithms (31) — by kind + DAL + availability
 *
 * The data is a single source of truth (SR-MDB-001); no client-side
 * mocks. The header shows schema sha + version so any drift between
 * UI build and backend codegen is visible at a glance.
 *
 * @req SR-MDB-001 single source of truth — UI consumes MDB through the router
 * @req SR-MDB-007 algorithm catalog browse + filter
 */
import { computed, onMounted } from 'vue'

import { t } from '@/i18n/useI18n'
import {
  AVAILABILITY_TONE,
  COMPONENT_KIND_TONE,
  DAL_TONE,
  type AlgorithmAvailability,
  type AlgorithmKind,
  type ComponentKind,
  type Dal,
  formatRange,
  formatRate,
  formatSchemaVersion,
  shortSha,
} from '@/api/mdb'
import { useMdbStore, type MdbTab } from '@/stores/useMdbStore'

const store = useMdbStore()

const TABS: ReadonlyArray<{ id: MdbTab; labelKey: string; countKey: keyof Counts }> = [
  { id: 'parameters', labelKey: 'mdbBrowser.tabParameters', countKey: 'parameters' },
  { id: 'commands', labelKey: 'mdbBrowser.tabCommands', countKey: 'commands' },
  { id: 'algorithms', labelKey: 'mdbBrowser.tabAlgorithms', countKey: 'algorithms' },
  { id: 'components', labelKey: 'mdbBrowser.tabComponents', countKey: 'components' },
] as const

interface Counts {
  parameters: number
  commands: number
  algorithms: number
  components: number
}

const counts = computed<Counts>(() => ({
  parameters: store.parameters.length,
  commands: store.commands.length,
  algorithms: store.algorithms.length,
  components: store.components.length,
}))

const filteredCounts = computed<Counts>(() => ({
  parameters: store.filteredParameters.length,
  commands: store.filteredCommands.length,
  algorithms: store.filteredAlgorithms.length,
  components: store.filteredComponents.length,
}))

const DAL_OPTIONS: ReadonlyArray<Dal> = ['A', 'B', 'C', 'D'] as const
const KIND_OPTIONS: ReadonlyArray<AlgorithmKind> = [
  'guidance',
  'control',
  'navigation',
  'allocation',
] as const
const AVAILABILITY_OPTIONS: ReadonlyArray<AlgorithmAvailability> = [
  'available',
  'beta',
  'experimental',
  'deprecated',
] as const
const COMPONENT_KIND_OPTIONS: ReadonlyArray<ComponentKind> = [
  'fc', 'imu', 'gps', 'baro', 'mag', 'pitot',
  'seeker', 'servo', 'pyro',
  'power', 'battery', 'comms', 'storage',
] as const

function selectRow(key: string): void {
  store.selectKey(key)
}

function pickTab(id: MdbTab): void {
  store.setTab(id)
}

function refreshNow(): void {
  void store.refresh(true)
}

onMounted(() => {
  void store.refresh()
})
</script>

<template>
  <section
    class="flex h-full min-h-[640px] flex-col gap-3 rounded-lg border border-slate-700 bg-slate-900/40 p-4"
    data-sr="SR-MDB-001"
  >
    <!-- ── Header ─────────────────────────────────────────────────────── -->
    <header class="flex flex-wrap items-center gap-3">
      <h1 class="text-lg font-semibold text-slate-100">{{ t('mdbBrowser.missionDatabase') }}</h1>
      <span class="rounded bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-slate-400">
        R3.15.9
      </span>

      <div
        v-if="store.health"
        class="flex flex-wrap items-center gap-2 rounded border border-slate-700 bg-slate-900/60 px-2 py-1 font-mono text-[10px] text-slate-400"
      >
        <span class="text-slate-500">{{ t('mdbBrowser.schema') }}</span>
        <span class="text-slate-200" :title="store.health.schema_sha256">
          {{ shortSha(store.health.schema_sha256) }}
        </span>
        <span class="text-slate-500">·</span>
        <span class="text-slate-500">v</span>
        <span class="text-slate-200">{{ formatSchemaVersion(store.health.schema_version) }}</span>
      </div>

      <button
        class="ml-auto rounded border border-slate-600 bg-slate-800 px-2 py-1 text-xs text-slate-200 transition-colors hover:border-cyan-500/60 hover:text-cyan-200 disabled:opacity-50"
        :disabled="store.loading"
        @click="refreshNow"
      >
        <span v-if="store.loading">{{ t('mdbBrowser.loading') }}</span>
        <span v-else>{{ t('mdbBrowser.refresh') }}</span>
      </button>
    </header>

    <!-- ── Tabs + counts ──────────────────────────────────────────────── -->
    <nav class="flex items-center gap-1 border-b border-slate-700">
      <button
        v-for="tab in TABS"
        :key="tab.id"
        class="relative flex items-center gap-2 px-3 py-2 text-sm transition-colors"
        :class="
          store.tab === tab.id
            ? 'border-b-2 border-cyan-400 text-cyan-200'
            : 'border-b-2 border-transparent text-slate-400 hover:text-slate-200'
        "
        :data-tab="tab.id"
        :aria-current="store.tab === tab.id ? 'page' : undefined"
        @click="pickTab(tab.id)"
      >
        <span>{{ t(tab.labelKey) }}</span>
        <span class="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
          {{ filteredCounts[tab.countKey] }}/{{ counts[tab.countKey] }}
        </span>
      </button>
    </nav>

    <!-- ── Filter strip ───────────────────────────────────────────────── -->
    <div class="flex flex-wrap items-center gap-2">
      <input
        v-model="store.filters.search"
        type="search"
        :placeholder="t('mdbBrowser.search')"
        class="min-w-[200px] flex-1 rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono text-xs text-slate-100 placeholder:text-slate-500"
        data-test="mdb-search"
      />

      <label class="text-xs text-slate-400">DAL
        <select
          v-model="store.filters.dal"
          class="ml-1 rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono text-xs text-slate-100"
          data-test="mdb-dal"
        >
          <option :value="null">{{ t('mdbBrowser.any') }}</option>
          <option v-for="d in DAL_OPTIONS" :key="d" :value="d">{{ d }}</option>
        </select>
      </label>

      <label v-if="store.tab === 'parameters'" class="text-xs text-slate-400">{{ t('mdbBrowser.category') }}
        <select
          v-model="store.filters.category"
          class="ml-1 rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono text-xs text-slate-100"
          data-test="mdb-category"
        >
          <option :value="null">{{ t('mdbBrowser.any') }}</option>
          <option v-for="c in store.categories" :key="c" :value="c">{{ c }}</option>
        </select>
      </label>

      <template v-if="store.tab === 'algorithms'">
        <label class="text-xs text-slate-400">{{ t('mdbBrowser.kind') }}
          <select
            v-model="store.filters.kind"
            class="ml-1 rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono text-xs text-slate-100"
            data-test="mdb-kind"
          >
            <option :value="null">{{ t('mdbBrowser.any') }}</option>
            <option v-for="k in KIND_OPTIONS" :key="k" :value="k">{{ k }}</option>
          </select>
        </label>

        <label class="text-xs text-slate-400">{{ t('mdbBrowser.availability') }}
          <select
            v-model="store.filters.availability"
            class="ml-1 rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono text-xs text-slate-100"
            data-test="mdb-availability"
          >
            <option :value="null">{{ t('mdbBrowser.any') }}</option>
            <option v-for="a in AVAILABILITY_OPTIONS" :key="a" :value="a">{{ a }}</option>
          </select>
        </label>
      </template>

      <label v-if="store.tab === 'components'" class="text-xs text-slate-400">{{ t('mdbBrowser.kind') }}
        <select
          v-model="store.filters.componentKind"
          class="ml-1 rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono text-xs text-slate-100"
          data-test="mdb-component-kind"
        >
          <option :value="null">{{ t('mdbBrowser.any') }}</option>
          <option v-for="k in COMPONENT_KIND_OPTIONS" :key="k" :value="k">{{ k }}</option>
        </select>
      </label>

      <button
        class="rounded border border-slate-700 px-2 py-1 text-[11px] text-slate-400 transition-colors hover:border-slate-500 hover:text-slate-200"
        @click="store.resetFilters"
      >
        {{ t('mdbBrowser.clear') }}
      </button>
    </div>

    <!-- ── Error ──────────────────────────────────────────────────────── -->
    <div
      v-if="store.error"
      role="alert"
      class="rounded bg-rose-900/40 px-3 py-2 font-mono text-xs text-rose-200"
    >{{ t('mdbBrowser.mdbError') }}{{ store.error }}</div>

    <!-- ── List + Detail ──────────────────────────────────────────────── -->
    <div class="grid flex-1 grid-cols-[minmax(0,1fr)_360px] gap-3 overflow-hidden">
      <!-- Left: list -->
      <div class="overflow-y-auto rounded border border-slate-700 bg-slate-950/50">
        <!-- Parameters list -->
        <table v-if="store.tab === 'parameters'" class="w-full font-mono text-xs" data-test="mdb-list-parameters">
          <thead class="sticky top-0 bg-slate-900/80 text-[10px] uppercase tracking-wider text-slate-500">
            <tr>
              <th class="px-2 py-1.5 text-left">{{ t('mdbBrowser.name') }}</th>
              <th class="px-2 py-1.5 text-left">{{ t('mdbBrowser.category') }}</th>
              <th class="px-2 py-1.5 text-left">{{ t('mdbBrowser.type') }}</th>
              <th class="px-2 py-1.5 text-left">{{ t('mdbBrowser.unit') }}</th>
              <th class="px-2 py-1.5 text-center">DAL</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="p in store.filteredParameters"
              :key="p.name"
              class="cursor-pointer border-t border-slate-800 transition-colors hover:bg-slate-800/40"
              :class="store.selectedKey === p.name ? 'bg-cyan-900/20' : ''"
              @click="selectRow(p.name)"
            >
              <td class="px-2 py-1 text-slate-100">{{ p.name }}</td>
              <td class="px-2 py-1 text-slate-400">{{ p.category }}</td>
              <td class="px-2 py-1 text-slate-400">{{ p.type }}</td>
              <td class="px-2 py-1 text-slate-400">{{ p.unit || '—' }}</td>
              <td class="px-2 py-1 text-center">
                <span class="rounded border px-1.5 py-0.5 text-[10px]" :class="DAL_TONE[p.dal]">
                  {{ p.dal }}
                </span>
              </td>
            </tr>
            <tr v-if="store.filteredParameters.length === 0">
              <td colspan="5" class="px-2 py-6 text-center text-slate-500">
                {{ store.loading ? t('mdbBrowser.loading') : t('mdbBrowser.noMatches') }}
              </td>
            </tr>
          </tbody>
        </table>

        <!-- Commands list -->
        <table v-else-if="store.tab === 'commands'" class="w-full font-mono text-xs" data-test="mdb-list-commands">
          <thead class="sticky top-0 bg-slate-900/80 text-[10px] uppercase tracking-wider text-slate-500">
            <tr>
              <th class="px-2 py-1.5 text-left">{{ t('mdbBrowser.name') }}</th>
              <th class="px-2 py-1.5 text-left">{{ t('mdbBrowser.args') }}</th>
              <th class="px-2 py-1.5 text-center">{{ t('mdbBrowser.verify') }}</th>
              <th class="px-2 py-1.5 text-center">DAL</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="c in store.filteredCommands"
              :key="c.name"
              class="cursor-pointer border-t border-slate-800 transition-colors hover:bg-slate-800/40"
              :class="store.selectedKey === c.name ? 'bg-cyan-900/20' : ''"
              @click="selectRow(c.name)"
            >
              <td class="px-2 py-1 text-slate-100">{{ c.name }}</td>
              <td class="px-2 py-1 text-slate-400">{{ c.args.length }}</td>
              <td class="px-2 py-1 text-center">
                <span
                  class="rounded px-1.5 py-0.5 text-[10px]"
                  :class="
                    c.verification_required
                      ? 'bg-amber-900/50 text-amber-200'
                      : 'bg-slate-800 text-slate-400'
                  "
                >{{ c.verification_required ? t('mdbBrowser.yes') : t('mdbBrowser.no') }}</span>
              </td>
              <td class="px-2 py-1 text-center">
                <span class="rounded border px-1.5 py-0.5 text-[10px]" :class="DAL_TONE[c.dal]">
                  {{ c.dal }}
                </span>
              </td>
            </tr>
            <tr v-if="store.filteredCommands.length === 0">
              <td colspan="4" class="px-2 py-6 text-center text-slate-500">
                {{ store.loading ? t('mdbBrowser.loading') : t('mdbBrowser.noMatches') }}
              </td>
            </tr>
          </tbody>
        </table>

        <!-- Components list -->
        <table v-else-if="store.tab === 'components'" class="w-full font-mono text-xs" data-test="mdb-list-components">
          <thead class="sticky top-0 bg-slate-900/80 text-[10px] uppercase tracking-wider text-slate-500">
            <tr>
              <th class="px-2 py-1.5 text-left">{{ t('mdbBrowser.slot') }}</th>
              <th class="px-2 py-1.5 text-left">{{ t('mdbBrowser.label') }}</th>
              <th class="px-2 py-1.5 text-center">{{ t('mdbBrowser.kind') }}</th>
              <th class="px-2 py-1.5 text-center">DAL</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="c in store.filteredComponents"
              :key="c.id"
              class="cursor-pointer border-t border-slate-800 transition-colors hover:bg-slate-800/40"
              :class="store.selectedKey === c.id ? 'bg-cyan-900/20' : ''"
              @click="selectRow(c.id)"
            >
              <td class="px-2 py-1 text-slate-100">{{ c.id }}</td>
              <td class="px-2 py-1 text-slate-300">{{ c.label }}</td>
              <td class="px-2 py-1 text-center">
                <span class="rounded border px-1.5 py-0.5 text-[10px]" :class="COMPONENT_KIND_TONE[c.kind]">
                  {{ c.kind }}
                </span>
              </td>
              <td class="px-2 py-1 text-center">
                <span class="rounded border px-1.5 py-0.5 text-[10px]" :class="DAL_TONE[c.dal]">
                  {{ c.dal }}
                </span>
              </td>
            </tr>
            <tr v-if="store.filteredComponents.length === 0">
              <td colspan="4" class="px-2 py-6 text-center text-slate-500">
                {{ store.loading ? t('mdbBrowser.loading') : t('mdbBrowser.noMatches') }}
              </td>
            </tr>
          </tbody>
        </table>

        <!-- Algorithms list -->
        <table v-else class="w-full font-mono text-xs" data-test="mdb-list-algorithms">
          <thead class="sticky top-0 bg-slate-900/80 text-[10px] uppercase tracking-wider text-slate-500">
            <tr>
              <th class="px-2 py-1.5 text-left">ID</th>
              <th class="px-2 py-1.5 text-left">{{ t('mdbBrowser.label') }}</th>
              <th class="px-2 py-1.5 text-left">{{ t('mdbBrowser.kind') }}</th>
              <th class="px-2 py-1.5 text-center">{{ t('mdbBrowser.availability') }}</th>
              <th class="px-2 py-1.5 text-center">DAL</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="a in store.filteredAlgorithms"
              :key="a.id"
              class="cursor-pointer border-t border-slate-800 transition-colors hover:bg-slate-800/40"
              :class="store.selectedKey === a.id ? 'bg-cyan-900/20' : ''"
              @click="selectRow(a.id)"
            >
              <td class="px-2 py-1 text-slate-100">{{ a.id }}</td>
              <td class="px-2 py-1 text-slate-300">{{ a.label }}</td>
              <td class="px-2 py-1 text-slate-400">{{ a.kind }}</td>
              <td class="px-2 py-1 text-center">
                <span class="rounded border px-1.5 py-0.5 text-[10px]" :class="AVAILABILITY_TONE[a.availability]">
                  {{ a.availability }}
                </span>
              </td>
              <td class="px-2 py-1 text-center">
                <span class="rounded border px-1.5 py-0.5 text-[10px]" :class="DAL_TONE[a.dal]">
                  {{ a.dal }}
                </span>
              </td>
            </tr>
            <tr v-if="store.filteredAlgorithms.length === 0">
              <td colspan="5" class="px-2 py-6 text-center text-slate-500">
                {{ store.loading ? t('mdbBrowser.loading') : t('mdbBrowser.noMatches') }}
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- Right: detail panel -->
      <aside class="overflow-y-auto rounded border border-slate-700 bg-slate-950/50 p-3" data-test="mdb-detail">
        <!-- Parameter detail -->
        <div v-if="store.selectedParameter" class="space-y-3 font-mono text-xs">
          <div class="flex flex-wrap items-center gap-2">
            <h2 class="text-sm text-slate-100">{{ store.selectedParameter.name }}</h2>
            <span class="rounded border px-1.5 py-0.5 text-[10px]" :class="DAL_TONE[store.selectedParameter.dal]">
              DAL {{ store.selectedParameter.dal }}
            </span>
          </div>
          <dl class="grid grid-cols-[80px_1fr] gap-x-2 gap-y-1 text-[11px]">
            <dt class="text-slate-500">{{ t('mdbBrowser.type') }}</dt><dd class="text-slate-200">{{ store.selectedParameter.type }}</dd>
            <dt class="text-slate-500">{{ t('mdbBrowser.unit') }}</dt><dd class="text-slate-200">{{ store.selectedParameter.unit || '—' }}</dd>
            <dt class="text-slate-500">{{ t('mdbBrowser.range') }}</dt><dd class="text-slate-200">{{ formatRange(store.selectedParameter.range, store.selectedParameter.unit) }}</dd>
            <dt class="text-slate-500">{{ t('mdbBrowser.category') }}</dt><dd class="text-slate-200">{{ store.selectedParameter.category }}</dd>
            <dt class="text-slate-500">{{ t('mdbBrowser.rate') }}</dt><dd class="text-slate-200">{{ formatRate(store.selectedParameter.rate_hz) }}</dd>
            <dt class="text-slate-500">{{ t('mdbBrowser.srRefs') }}</dt>
            <dd class="text-slate-200">
              <span v-for="r in store.selectedParameter.srs_refs" :key="r" class="mr-1 inline-block rounded bg-slate-800 px-1.5 py-0.5 text-[10px]">{{ r }}</span>
              <span v-if="store.selectedParameter.srs_refs.length === 0" class="text-slate-500">—</span>
            </dd>
          </dl>
          <p class="rounded bg-slate-800/50 p-2 text-[11px] leading-relaxed text-slate-300">
            {{ store.selectedParameter.description_en }}
          </p>
          <p
            v-if="store.selectedParameter.description_ar"
            dir="rtl"
            class="rounded bg-slate-800/50 p-2 text-[11px] leading-relaxed text-slate-300"
          >
            {{ store.selectedParameter.description_ar }}
          </p>
        </div>

        <!-- Command detail -->
        <div v-else-if="store.selectedCommand" class="space-y-3 font-mono text-xs">
          <div class="flex flex-wrap items-center gap-2">
            <h2 class="text-sm text-slate-100">{{ store.selectedCommand.name }}</h2>
            <span class="rounded border px-1.5 py-0.5 text-[10px]" :class="DAL_TONE[store.selectedCommand.dal]">
              DAL {{ store.selectedCommand.dal }}
            </span>
            <span
              v-if="store.selectedCommand.verification_required"
              class="rounded bg-amber-900/50 px-1.5 py-0.5 text-[10px] text-amber-200"
            >{{ t('mdbBrowser.verificationRequired') }}</span>
          </div>
          <p class="rounded bg-slate-800/50 p-2 text-[11px] leading-relaxed text-slate-300">
            {{ store.selectedCommand.description_en }}
          </p>
          <div>
            <div class="mb-1 text-[10px] uppercase tracking-wider text-slate-500">{{ t('mdbBrowser.arguments') }}</div>
            <ul v-if="store.selectedCommand.args.length > 0" class="space-y-1">
              <li
                v-for="arg in store.selectedCommand.args"
                :key="arg.name"
                class="rounded border border-slate-800 bg-slate-900/40 p-2"
              >
                <div class="flex items-center justify-between">
                  <span class="text-slate-100">{{ arg.name }}</span>
                  <span class="text-slate-500">{{ arg.type }}</span>
                </div>
                <div v-if="arg.range" class="text-[10px] text-slate-400">{{ t('mdbBrowser.rangeColon') }} {{ formatRange(arg.range) }}</div>
                <div v-if="arg.values && arg.values.length > 0" class="text-[10px] text-slate-400">
                  {{ t('mdbBrowser.valuesColon') }} {{ arg.values.join(', ') }}
                </div>
                <div v-if="arg.max_length != null" class="text-[10px] text-slate-400">
                  {{ t('mdbBrowser.maxLengthColon') }} {{ arg.max_length }}
                </div>
              </li>
            </ul>
            <div v-else class="text-[11px] text-slate-500">{{ t('mdbBrowser.noArguments') }}</div>
          </div>
          <dl class="grid grid-cols-[80px_1fr] gap-x-2 gap-y-1 text-[11px]">
            <dt class="text-slate-500">{{ t('mdbBrowser.srRefs') }}</dt>
            <dd class="text-slate-200">
              <span v-for="r in store.selectedCommand.srs_refs" :key="r" class="mr-1 inline-block rounded bg-slate-800 px-1.5 py-0.5 text-[10px]">{{ r }}</span>
              <span v-if="store.selectedCommand.srs_refs.length === 0" class="text-slate-500">—</span>
            </dd>
          </dl>
        </div>

        <!-- Algorithm detail -->
        <div v-else-if="store.selectedAlgorithm" class="space-y-3 font-mono text-xs">
          <div class="flex flex-wrap items-center gap-2">
            <h2 class="text-sm text-slate-100">{{ store.selectedAlgorithm.id }}</h2>
            <span class="rounded border px-1.5 py-0.5 text-[10px]" :class="DAL_TONE[store.selectedAlgorithm.dal]">
              DAL {{ store.selectedAlgorithm.dal }}
            </span>
            <span class="rounded border px-1.5 py-0.5 text-[10px]" :class="AVAILABILITY_TONE[store.selectedAlgorithm.availability]">
              {{ store.selectedAlgorithm.availability }}
            </span>
          </div>
          <div class="text-slate-200">{{ store.selectedAlgorithm.label }}</div>
          <dl class="grid grid-cols-[80px_1fr] gap-x-2 gap-y-1 text-[11px]">
            <dt class="text-slate-500">{{ t('mdbBrowser.kind') }}</dt><dd class="text-slate-200">{{ store.selectedAlgorithm.kind }}</dd>
            <dt class="text-slate-500">{{ t('mdbBrowser.phases') }}</dt>
            <dd class="text-slate-200">
              <span v-for="ph in store.selectedAlgorithm.phases" :key="ph" class="mr-1 inline-block rounded bg-slate-800 px-1.5 py-0.5 text-[10px]">{{ ph }}</span>
              <span v-if="store.selectedAlgorithm.phases.length === 0" class="text-slate-500">—</span>
            </dd>
            <dt class="text-slate-500">{{ t('mdbBrowser.srRefs') }}</dt>
            <dd class="text-slate-200">
              <span v-for="r in store.selectedAlgorithm.srs_refs" :key="r" class="mr-1 inline-block rounded bg-slate-800 px-1.5 py-0.5 text-[10px]">{{ r }}</span>
              <span v-if="store.selectedAlgorithm.srs_refs.length === 0" class="text-slate-500">—</span>
            </dd>
          </dl>
          <p class="rounded bg-slate-800/50 p-2 text-[11px] leading-relaxed text-slate-300">
            {{ store.selectedAlgorithm.description_en }}
          </p>
          <p
            v-if="store.selectedAlgorithm.description_ar"
            dir="rtl"
            class="rounded bg-slate-800/50 p-2 text-[11px] leading-relaxed text-slate-300"
          >
            {{ store.selectedAlgorithm.description_ar }}
          </p>
        </div>

        <!-- Component detail -->
        <div v-else-if="store.selectedComponent" class="space-y-3 font-mono text-xs">
          <div class="flex flex-wrap items-center gap-2">
            <h2 class="text-sm text-slate-100">{{ store.selectedComponent.id }}</h2>
            <span class="rounded border px-1.5 py-0.5 text-[10px]" :class="DAL_TONE[store.selectedComponent.dal]">
              DAL {{ store.selectedComponent.dal }}
            </span>
            <span class="rounded border px-1.5 py-0.5 text-[10px]" :class="COMPONENT_KIND_TONE[store.selectedComponent.kind]">
              {{ store.selectedComponent.kind }}
            </span>
          </div>
          <div class="text-slate-200">{{ store.selectedComponent.label }}</div>
          <dl class="grid grid-cols-[80px_1fr] gap-x-2 gap-y-1 text-[11px]">
            <dt class="text-slate-500">{{ t('mdbBrowser.srRefs') }}</dt>
            <dd class="text-slate-200">
              <span v-for="r in store.selectedComponent.srs_refs" :key="r" class="mr-1 inline-block rounded bg-slate-800 px-1.5 py-0.5 text-[10px]">{{ r }}</span>
              <span v-if="store.selectedComponent.srs_refs.length === 0" class="text-slate-500">—</span>
            </dd>
          </dl>
          <p class="rounded bg-slate-800/50 p-2 text-[11px] leading-relaxed text-slate-300">
            {{ store.selectedComponent.description_en }}
          </p>
          <p
            v-if="store.selectedComponent.description_ar"
            dir="rtl"
            class="rounded bg-slate-800/50 p-2 text-[11px] leading-relaxed text-slate-300"
          >
            {{ store.selectedComponent.description_ar }}
          </p>
        </div>

        <!-- Empty state -->
        <div v-else class="grid h-full place-items-center text-center text-slate-500">
          <div>
            <div class="text-xs">{{ t('mdbBrowser.selectRow') }}</div>
            <div class="mt-2 text-[10px] text-slate-600">
              {{ t('mdbBrowser.countsSummary', { p: counts.parameters, c: counts.commands, a: counts.algorithms, co: counts.components }) }}
            </div>
          </div>
        </div>
      </aside>
    </div>
  </section>
</template>
