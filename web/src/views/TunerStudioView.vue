<script setup lang="ts">
/**
 * TunerStudioView — Smart Tuner Studio (DESIGN_VISION §10.2.6).
 *
 * Operator workflow:
 *   1. Pick a baseline flight (via the route param).
 *   2. Choose an objective KPI (`minimize` / `maximize`) + constraints.
 *   3. Toggle the search space (per-knob low/high sliders).
 *   4. Run an LHS search — the backend scores candidates analytically
 *      against the sensitivity table.
 *   5. Inspect the Pareto front + top candidates.
 *   6. Apply a candidate → backend renders a YAML diff that the
 *      engineer pastes into Stage 3.6.
 *
 * The view never writes parameters directly — Apply produces a diff
 * that the engineer reviews and copies.
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  Activity,
  Check,
  Copy,
  Download,
  Loader2,
  Plus,
  Sliders,
  Target,
  Trash2,
} from 'lucide-vue-next'
import {
  applyTunerCandidate,
  getFlight,
  listTunerKnobs,
  listTunerMetrics,
  runTunerSearch,
} from '@/api/gcs'
import type {
  ExpectedRunSpec,
  FlightDetail,
  TunerCandidate,
  TunerConstraint,
  TunerKnob,
  TunerMetric,
  TunerSearchReport,
} from '@/api/gcs'
import { t } from '@/i18n/useI18n'
import { useToastStore } from '@/stores/useToastStore'
import { DEFAULT_SIM_DT_S } from '@/types/sim'

const route = useRoute()
const router = useRouter()
const toasts = useToastStore()

const flightId = computed(() => String(route.params.flightId ?? ''))

// ── Setup state ────────────────────────────────────────────────────────────
const detail = ref<FlightDetail | null>(null)
const knobs = ref<TunerKnob[]>([])
const metrics = ref<TunerMetric[]>([])
const loading = ref(false)

// Per-knob enabled flag + (low, high) bounds. Defaults to ±25 % around
// each knob's baseline value, clamped to the registry bounds.
interface KnobConfig {
  enabled: boolean
  low: number
  high: number
}
const knobConfig = ref<Record<string, KnobConfig>>({})

const objective = ref<string>('rmsPitchDevDeg')
const direction = ref<'minimize' | 'maximize'>('minimize')
const iterations = ref(50)
const seed = ref<number | null>(null)
const constraints = ref<TunerConstraint[]>([])

// Default expected baseline used when the flight has no prior diagnostic.
// Operators can edit these inline before running the search.
const expected = ref<ExpectedRunSpec>({
  preset: 'single_stage_tactical',
  dt: DEFAULT_SIM_DT_S,
  duration: 30,
  history_min_dt: 0.05,
  stop_on_ground_impact: false,
  launch_pitch_deg: 90,
  launch_heading_deg: 0,
})

// ── Search results ─────────────────────────────────────────────────────────
const searching = ref(false)
const search = ref<TunerSearchReport | null>(null)
const selectedIdx = ref<number | null>(null)
const applying = ref(false)
const applyResult = ref<{ yamlDiff: string; gains: Record<string, number> } | null>(null)

// ── Lifecycle ──────────────────────────────────────────────────────────────
onMounted(async () => {
  loading.value = true
  try {
    const [d, ks, ms] = await Promise.all([
      getFlight(flightId.value).catch(() => null),
      listTunerKnobs(),
      listTunerMetrics(),
    ])
    detail.value = d
    knobs.value = ks
    metrics.value = ms
    // Seed the per-knob config with a default ±25% window around the baseline.
    const cfg: Record<string, KnobConfig> = {}
    for (const k of ks) {
      const half = Math.max(Math.abs(k.value) * 0.25, k.step * k.value * 2)
      cfg[k.paramKey] = {
        enabled: k.category === 'gnc',     // default: search GNC knobs only
        low: Math.max(k.value - half, k.minValue),
        high: Math.min(k.value + half, k.maxValue),
      }
    }
    knobConfig.value = cfg
  } catch (e: unknown) {
    toasts.error(t('tuner.toastSetupFailed'), (e as Error).message)
  } finally {
    loading.value = false
  }
})

// ── Computed ───────────────────────────────────────────────────────────────
const enabledKnobs = computed(() =>
  knobs.value.filter((k) => knobConfig.value[k.paramKey]?.enabled),
)

const candidates = computed<TunerCandidate[]>(() => search.value?.candidates ?? [])
const baselineCandidate = computed<TunerCandidate | null>(() => {
  const arr = candidates.value
  return arr.length ? arr[arr.length - 1] : null   // baseline always appended last
})
const selectedCandidate = computed<TunerCandidate | null>(() =>
  selectedIdx.value !== null ? candidates.value[selectedIdx.value] ?? null : null,
)

// Pareto chart axes — overshoot vs settling proxy.
const PARETO_X = 'maxPitchDevDeg'
const PARETO_Y = 'rmsPitchDevDeg'

interface PlottedPoint {
  cx: number
  cy: number
  index: number
  feasible: boolean
  pareto: boolean
  isBaseline: boolean
  isSelected: boolean
}

const paretoBounds = computed(() => {
  if (!candidates.value.length) return { xMin: 0, xMax: 1, yMin: 0, yMax: 1 }
  const xs: number[] = []
  const ys: number[] = []
  for (const c of candidates.value) {
    const x = c.metrics[PARETO_X]
    const y = c.metrics[PARETO_Y]
    if (typeof x === 'number') xs.push(x)
    if (typeof y === 'number') ys.push(y)
  }
  return {
    xMin: Math.min(...xs),
    xMax: Math.max(...xs),
    yMin: Math.min(...ys),
    yMax: Math.max(...ys),
  }
})

const paretoPoints = computed<PlottedPoint[]>(() => {
  const { xMin, xMax, yMin, yMax } = paretoBounds.value
  const xRange = xMax - xMin || 1
  const yRange = yMax - yMin || 1
  const W = 540
  const H = 280
  const PADX = 36
  const PADY = 24
  const out: PlottedPoint[] = []
  for (const c of candidates.value) {
    const x = c.metrics[PARETO_X]
    const y = c.metrics[PARETO_Y]
    if (typeof x !== 'number' || typeof y !== 'number') continue
    const cx = PADX + ((x - xMin) / xRange) * (W - 2 * PADX)
    const cy = H - PADY - ((y - yMin) / yRange) * (H - 2 * PADY)
    out.push({
      cx,
      cy,
      index: c.index,
      feasible: c.feasible,
      pareto: c.pareto,
      isBaseline: c === baselineCandidate.value,
      isSelected: selectedIdx.value === c.index,
    })
  }
  return out
})

// Quick metric lookup for the Top candidates table.
const metricLabel = (key: string) => metrics.value.find((m) => m.key === key)?.label ?? key

function fmt(v: number | undefined, digits = 3): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—'
  return v.toFixed(digits)
}

function deltaPct(actual: number | undefined, baseline: number | undefined): string {
  if (actual === undefined || baseline === undefined || baseline === 0) return ''
  const pct = ((actual - baseline) / Math.abs(baseline)) * 100
  return `${pct >= 0 ? '+' : ''}${pct.toFixed(1)}%`
}

// ── Actions ────────────────────────────────────────────────────────────────
async function runSearch() {
  if (searching.value) return
  if (enabledKnobs.value.length === 0) {
    toasts.warning(t('tuner.toastEmptySpace'), t('tuner.toastEnableKnob'))
    return
  }
  searching.value = true
  applyResult.value = null
  selectedIdx.value = null
  try {
    const out = await runTunerSearch(flightId.value, {
      expectedRun: expected.value,
      objectiveMetric: objective.value,
      objectiveDirection: direction.value,
      iterations: iterations.value,
      seed: seed.value ?? undefined,
      searchSpace: enabledKnobs.value.map((k) => ({
        paramKey: k.paramKey,
        low: knobConfig.value[k.paramKey].low,
        high: knobConfig.value[k.paramKey].high,
      })),
      constraints: constraints.value,
    })
    search.value = out.search
    if (out.search.topK.length) {
      selectedIdx.value = out.search.topK[0]
    }
    toasts.success(t('tuner.toastSearchComplete'), out.search.note)
  } catch (e: unknown) {
    const err = e as { response?: { data?: { detail?: string } } }
    toasts.error(t('tuner.toastSearchFailed'), err.response?.data?.detail ?? (e as Error).message)
  } finally {
    searching.value = false
  }
}

async function applySelected() {
  if (!selectedCandidate.value || applying.value) return
  applying.value = true
  try {
    const out = await applyTunerCandidate(flightId.value, selectedCandidate.value.gains)
    applyResult.value = { yamlDiff: out.yamlDiff, gains: out.gains }
    toasts.success(t('tuner.toastYamlReady'), t('tuner.toastYamlReadyHint'))
  } catch (e: unknown) {
    const err = e as { response?: { data?: { detail?: string } } }
    toasts.error(t('tuner.toastApplyFailed'), err.response?.data?.detail ?? (e as Error).message)
  } finally {
    applying.value = false
  }
}

async function copyDiff() {
  if (!applyResult.value) return
  try {
    await navigator.clipboard.writeText(applyResult.value.yamlDiff)
    toasts.success(t('tuner.toastCopiedDiff'))
  } catch {
    toasts.warning(t('tuner.toastCopyFailed'), t('tuner.toastCopyFailedHint'))
  }
}

function downloadDiff() {
  if (!applyResult.value) return
  const blob = new Blob([applyResult.value.yamlDiff], { type: 'text/yaml' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `${flightId.value.slice(0, 8)}_tuner_diff.yaml`
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
  URL.revokeObjectURL(url)
}

function addConstraint() {
  constraints.value.push({ metric: 'maxQpa', op: '<=', value: 80000 })
}
function removeConstraint(i: number) {
  constraints.value.splice(i, 1)
}

function resetKnobBounds(k: TunerKnob) {
  const half = Math.max(Math.abs(k.value) * 0.25, k.step * k.value * 2)
  knobConfig.value[k.paramKey] = {
    enabled: knobConfig.value[k.paramKey]?.enabled ?? false,
    low: Math.max(k.value - half, k.minValue),
    high: Math.min(k.value + half, k.maxValue),
  }
}
</script>

<template>
  <div class="min-h-screen bg-graphite-deeper">
    <header class="sticky top-0 z-20 flex items-center gap-6 border-b border-line bg-graphite-deeper/95 px-6 py-3 backdrop-blur-md">
      <button
        class="text-2xs text-text-muted hover:text-text-primary"
        @click="router.back()"
      >
        {{ t('tuner.back') }}
      </button>
      <div>
        <div class="text-2xs text-text-muted">{{ t('tuner.title') }}</div>
        <div class="font-display text-md font-medium text-text-primary">
          {{ detail?.missionName ?? flightId.slice(0, 8) }}
        </div>
      </div>
      <div class="ml-auto inline-flex items-center gap-2 rounded-full border border-accent/30 bg-accent/[0.05] px-3 py-1 text-2xs text-accent">
        <Sliders :size="11" :stroke-width="1.6" />
        <span>{{ t('tuner.lhsIterations', { n: iterations }) }}</span>
      </div>
    </header>

    <main class="mx-auto max-w-screen-2xl space-y-8 px-6 py-8">
      <!-- Loading -->
      <div v-if="loading" class="flex items-center justify-center py-16 text-2xs text-text-muted">
        <Loader2 :size="14" :stroke-width="1.6" class="mr-2 animate-spin" />
        <span>{{ t('tuner.loadingRegistry') }}</span>
      </div>

      <template v-else>
        <!-- Objective + constraints -->
        <section class="space-y-5 rounded-2xl border border-line bg-graphite-surface/30 p-6">
          <div class="grid grid-cols-1 gap-4 md:grid-cols-3">
            <label class="space-y-2">
              <div class="text-2xs text-text-muted">{{ t('tuner.objective') }}</div>
              <select
                v-model="objective"
                class="block w-full rounded-md border-0 border-b border-line bg-transparent py-2 font-mono text-2xs text-text-primary focus:border-accent focus:outline-none focus:ring-0"
              >
                <option v-for="m in metrics" :key="m.key" :value="m.key">{{ m.label }}</option>
              </select>
            </label>
            <label class="space-y-2">
              <div class="text-2xs text-text-muted">{{ t('tuner.direction') }}</div>
              <select
                v-model="direction"
                class="block w-full rounded-md border-0 border-b border-line bg-transparent py-2 font-mono text-2xs text-text-primary focus:border-accent focus:outline-none focus:ring-0"
              >
                <option value="minimize">{{ t('tuner.minimize') }}</option>
                <option value="maximize">{{ t('tuner.maximize') }}</option>
              </select>
            </label>
            <label class="space-y-2">
              <div class="text-2xs text-text-muted">{{ t('tuner.iterations') }}</div>
              <input
                v-model.number="iterations"
                type="number" min="4" max="500" step="1"
                class="block w-full border-0 border-b border-line bg-transparent py-2 font-mono text-2xs tabular-nums text-text-primary focus:border-accent focus:outline-none focus:ring-0"
              />
            </label>
          </div>

          <!-- Constraints -->
          <div class="space-y-2">
            <div class="flex items-center justify-between">
              <div class="text-2xs text-text-muted">
                {{ t('tuner.constraints', { n: constraints.length }) }}
              </div>
              <button
                class="inline-flex items-center gap-1.5 rounded-full border border-line px-3 py-1 text-2xs text-text-secondary hover:text-text-primary"
                @click="addConstraint"
              >
                <Plus :size="11" :stroke-width="1.6" />
                <span>{{ t('tuner.add') }}</span>
              </button>
            </div>
            <div
              v-for="(c, i) in constraints"
              :key="i"
              class="flex flex-wrap items-center gap-3 rounded-md border border-line/50 bg-graphite-deeper/30 px-3 py-2 font-mono text-3xs"
            >
              <select
                v-model="c.metric"
                class="rounded border-0 border-b border-line bg-transparent py-1 text-text-primary focus:border-accent focus:outline-none focus:ring-0"
              >
                <option v-for="m in metrics" :key="m.key" :value="m.key">{{ m.label }}</option>
              </select>
              <select
                v-model="c.op"
                class="rounded border-0 border-b border-line bg-transparent py-1 text-text-primary focus:border-accent focus:outline-none focus:ring-0"
              >
                <option value="<=">≤</option>
                <option value=">=">≥</option>
                <option value="<">&lt;</option>
                <option value=">">&gt;</option>
              </select>
              <input
                v-model.number="c.value"
                type="number" step="any"
                class="w-32 border-0 border-b border-line bg-transparent py-1 tabular-nums text-text-primary focus:border-accent focus:outline-none focus:ring-0"
              />
              <button
                class="ml-auto rounded-full border border-line px-2 py-1 text-text-muted hover:text-danger"
                :aria-label="t('tuner.removeConstraint')"
                @click="removeConstraint(i)"
              >
                <Trash2 :size="11" :stroke-width="1.6" />
              </button>
            </div>
          </div>
        </section>

        <!-- Search space -->
        <section class="rounded-2xl border border-line bg-graphite-surface/30 p-6">
          <div class="mb-4 flex items-center justify-between">
            <div>
              <div class="text-2xs text-text-muted">{{ t('tuner.searchSpace') }}</div>
              <div class="font-display text-md text-text-primary">
                {{ t('tuner.knobsEnabled', { n: enabledKnobs.length, m: knobs.length }) }}
              </div>
            </div>
            <button
              class="inline-flex items-center gap-2 rounded-full bg-accent px-5 py-2 text-2xs text-graphite-deeper transition-shadow hover:shadow-[0_8px_36px_rgba(79,184,214,0.30)] disabled:cursor-not-allowed disabled:opacity-30"
              :disabled="searching || enabledKnobs.length === 0"
              @click="runSearch"
            >
              <Loader2 v-if="searching" :size="13" :stroke-width="1.6" class="animate-spin" />
              <Target v-else :size="13" :stroke-width="1.6" />
              <span>{{ searching ? t('tuner.searching') : t('tuner.runSearch') }}</span>
            </button>
          </div>
          <table class="w-full font-mono text-3xs tabular-nums">
            <thead>
              <tr class="border-b border-line/50 text-left text-text-muted">
                <th class="py-2 pr-3">{{ t('tuner.thOn') }}</th>
                <th class="py-2 pr-3">{{ t('tuner.thKnob') }}</th>
                <th class="py-2 pr-3">{{ t('tuner.thBaseline') }}</th>
                <th class="py-2 pr-3">{{ t('tuner.thLow') }}</th>
                <th class="py-2 pr-3">{{ t('tuner.thHigh') }}</th>
                <th class="py-2 pr-3">{{ t('tuner.thDrives') }}</th>
                <th class="py-2"></th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="k in knobs"
                :key="k.paramKey"
                class="border-b border-line/20 last:border-b-0"
                :class="knobConfig[k.paramKey]?.enabled ? 'text-text-primary' : 'text-text-muted'"
              >
                <td class="py-1.5 pr-3">
                  <input
                    type="checkbox"
                    :checked="knobConfig[k.paramKey]?.enabled"
                    class="accent-accent"
                    @change="(ev) => { const cfg = knobConfig[k.paramKey]; if (cfg) cfg.enabled = (ev.target as HTMLInputElement).checked }"
                  />
                </td>
                <td class="py-1.5 pr-3">
                  <div>{{ k.label }}</div>
                  <div class="text-[10px] text-text-muted">{{ k.paramKey }}</div>
                </td>
                <td class="py-1.5 pr-3 text-text-secondary">
                  {{ k.value.toFixed(3) }} <span class="text-text-muted">{{ k.unit }}</span>
                </td>
                <td class="py-1.5 pr-3">
                  <input
                    v-model.number="knobConfig[k.paramKey].low"
                    type="number" step="any"
                    :min="k.minValue" :max="k.maxValue"
                    class="w-24 border-0 border-b border-line bg-transparent py-1 tabular-nums focus:border-accent focus:outline-none focus:ring-0"
                  />
                </td>
                <td class="py-1.5 pr-3">
                  <input
                    v-model.number="knobConfig[k.paramKey].high"
                    type="number" step="any"
                    :min="k.minValue" :max="k.maxValue"
                    class="w-24 border-0 border-b border-line bg-transparent py-1 tabular-nums focus:border-accent focus:outline-none focus:ring-0"
                  />
                </td>
                <td class="py-1.5 pr-3 text-[10px] text-text-muted">
                  {{ k.sensitiveTo.join(', ') || '—' }}
                </td>
                <td class="py-1.5 text-right">
                  <button class="text-text-muted hover:text-text-primary" @click="resetKnobBounds(k)">{{ t('tuner.reset') }}</button>
                </td>
              </tr>
            </tbody>
          </table>
        </section>

        <!-- Results -->
        <template v-if="search">
          <section class="rounded-2xl border border-success/30 bg-success/[0.04] p-6">
            <div class="text-2xs text-success">{{ search.note }}</div>
            <div class="mt-3 grid grid-cols-2 gap-4 sm:grid-cols-4">
              <div>
                <div class="text-2xs text-text-muted">{{ t('tuner.objective') }}</div>
                <div class="mt-1 font-display text-md tabular-nums text-text-primary">
                  {{ metricLabel(search.objectiveMetric) }}
                </div>
              </div>
              <div>
                <div class="text-2xs text-text-muted">{{ t('tuner.thBaseline') }}</div>
                <div class="mt-1 font-display text-md tabular-nums text-text-primary">
                  {{ fmt(search.baselineMetrics[search.objectiveMetric]) }}
                </div>
              </div>
              <div>
                <div class="text-2xs text-text-muted">{{ t('tuner.bestFeasible') }}</div>
                <div class="mt-1 font-display text-md tabular-nums text-success">
                  {{ search.topK.length ? fmt(candidates[search.topK[0]]?.metrics[search.objectiveMetric]) : '—' }}
                </div>
              </div>
              <div>
                <div class="text-2xs text-text-muted">{{ t('tuner.pareto') }}</div>
                <div class="mt-1 font-display text-md tabular-nums text-text-primary">
                  {{ t('tuner.candidatesN', { n: search.paretoIndices.length }) }}
                </div>
              </div>
            </div>
          </section>

          <!-- Pareto chart -->
          <section class="rounded-2xl border border-line bg-graphite-surface/30 p-6">
            <div class="text-2xs text-text-muted">
              {{ t('tuner.paretoFront', { x: metricLabel(PARETO_X), y: metricLabel(PARETO_Y) }) }}
            </div>
            <svg viewBox="0 0 540 280" class="mt-4 h-72 w-full">
              <line x1="36" y1="256" x2="504" y2="256" stroke="#222428" stroke-width="0.5" />
              <line x1="36" y1="24" x2="36" y2="256" stroke="#222428" stroke-width="0.5" />
              <g
                v-for="p in paretoPoints"
                :key="p.index"
                :transform="`translate(${p.cx} ${p.cy})`"
                class="cursor-pointer"
                @click="selectedIdx = p.index"
              >
                <circle
                  :r="p.isSelected ? 7 : p.isBaseline ? 6 : p.pareto ? 5 : 3.5"
                  :fill="p.isBaseline ? '#94A3B8' : p.feasible ? (p.pareto ? '#5DD39E' : '#4FB8D6') : '#444'"
                  :fill-opacity="p.feasible ? (p.pareto ? 0.9 : 0.55) : 0.25"
                  :stroke="p.isSelected ? '#F1F5F9' : 'none'"
                  stroke-width="1.5"
                />
              </g>
            </svg>
            <div class="mt-3 flex flex-wrap gap-4 font-mono text-3xs text-text-muted">
              <span class="inline-flex items-center gap-1.5">
                <span class="h-2.5 w-2.5 rounded-full bg-success/90" /> {{ t('tuner.legendPareto') }}
              </span>
              <span class="inline-flex items-center gap-1.5">
                <span class="h-2.5 w-2.5 rounded-full bg-accent/55" /> {{ t('tuner.legendFeasible') }}
              </span>
              <span class="inline-flex items-center gap-1.5">
                <span class="h-2.5 w-2.5 rounded-full bg-text-muted/70" /> {{ t('tuner.legendBaseline') }}
              </span>
              <span class="inline-flex items-center gap-1.5">
                <span class="h-2.5 w-2.5 rounded-full bg-line/50" /> {{ t('tuner.legendInfeasible') }}
              </span>
            </div>
          </section>

          <!-- Top candidates -->
          <section class="rounded-2xl border border-line bg-graphite-surface/30 p-6">
            <div class="mb-4 text-2xs text-text-muted">
              {{ t('tuner.topCandidates', { n: Math.min(10, search.topK.length) }) }}
            </div>
            <table class="w-full font-mono text-3xs tabular-nums">
              <thead>
                <tr class="border-b border-line/50 text-left text-text-muted">
                  <th class="py-2 pr-3">#</th>
                  <th class="py-2 pr-3">{{ metricLabel(search.objectiveMetric) }}</th>
                  <th class="py-2 pr-3">{{ t('tuner.thVsBaseline') }}</th>
                  <th v-for="k in enabledKnobs.slice(0, 3)" :key="k.paramKey" class="py-2 pr-3">
                    {{ k.paramKey.split('.').pop() }}
                  </th>
                  <th class="py-2"></th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="idx in search.topK"
                  :key="idx"
                  class="cursor-pointer border-b border-line/20 hover:bg-graphite-deeper/30"
                  :class="selectedIdx === idx ? 'bg-accent/[0.06] text-text-primary' : 'text-text-secondary'"
                  @click="selectedIdx = idx"
                >
                  <td class="py-1.5 pr-3">{{ idx }}</td>
                  <td class="py-1.5 pr-3 text-text-primary">
                    {{ fmt(candidates[idx]?.metrics[search.objectiveMetric]) }}
                  </td>
                  <td class="py-1.5 pr-3" :class="(candidates[idx]?.metrics[search.objectiveMetric] ?? 0) < (search.baselineMetrics[search.objectiveMetric] ?? 0) ? 'text-success' : 'text-warning'">
                    {{ deltaPct(candidates[idx]?.metrics[search.objectiveMetric], search.baselineMetrics[search.objectiveMetric]) }}
                  </td>
                  <td v-for="k in enabledKnobs.slice(0, 3)" :key="k.paramKey" class="py-1.5 pr-3">
                    {{ fmt(candidates[idx]?.gains[k.paramKey], 3) }}
                  </td>
                  <td class="py-1.5 text-right">
                    <Check v-if="candidates[idx]?.pareto" :size="11" :stroke-width="1.6" class="inline text-success" />
                  </td>
                </tr>
              </tbody>
            </table>
          </section>

          <!-- Selected candidate detail + Apply -->
          <section v-if="selectedCandidate" class="space-y-4 rounded-2xl border border-accent/30 bg-accent/[0.04] p-6">
            <div class="flex flex-wrap items-baseline justify-between gap-3">
              <div>
                <div class="text-2xs text-accent">{{ t('tuner.selectedCandidate') }}</div>
                <div class="mt-1 font-display text-md text-text-primary">
                  {{ t('tuner.candidateScore', { n: selectedCandidate.index, s: fmt(selectedCandidate.score) }) }}
                </div>
              </div>
              <button
                class="inline-flex items-center gap-2 rounded-full bg-accent px-5 py-2 text-2xs text-graphite-deeper transition-shadow hover:shadow-[0_8px_36px_rgba(79,184,214,0.30)] disabled:cursor-not-allowed disabled:opacity-30"
                :disabled="applying"
                @click="applySelected"
              >
                <Loader2 v-if="applying" :size="13" :stroke-width="1.6" class="animate-spin" />
                <Activity v-else :size="13" :stroke-width="1.6" />
                <span>{{ applying ? t('tuner.generating') : t('tuner.applyYamlDiff') }}</span>
              </button>
            </div>

            <div class="grid grid-cols-1 gap-4 lg:grid-cols-2">
              <div class="rounded-md border border-line bg-graphite-deeper/30 p-3">
                <div class="text-2xs text-text-muted">{{ t('tuner.predictedKpis') }}</div>
                <ul class="mt-2 space-y-1 font-mono text-3xs tabular-nums">
                  <li v-for="m in metrics" :key="m.key" class="flex items-baseline justify-between gap-2">
                    <span class="text-text-secondary">{{ m.label }}</span>
                    <span class="text-text-primary">
                      {{ fmt(selectedCandidate.metrics[m.key]) }}
                      <span class="ml-1 text-3xs"
                        :class="(selectedCandidate.metrics[m.key] ?? 0) < (search.baselineMetrics[m.key] ?? 0) ? 'text-success' : 'text-warning'">
                        ({{ deltaPct(selectedCandidate.metrics[m.key], search.baselineMetrics[m.key]) }})
                      </span>
                    </span>
                  </li>
                </ul>
              </div>
              <div class="rounded-md border border-line bg-graphite-deeper/30 p-3">
                <div class="text-2xs text-text-muted">{{ t('tuner.candidateGains') }}</div>
                <ul class="mt-2 space-y-1 font-mono text-3xs tabular-nums">
                  <li v-for="(v, k) in selectedCandidate.gains" :key="k" class="flex items-baseline justify-between gap-2">
                    <span class="text-text-secondary">{{ k }}</span>
                    <span class="text-text-primary">{{ fmt(v, 4) }}</span>
                  </li>
                </ul>
              </div>
            </div>

            <!-- Apply result -->
            <div v-if="applyResult" class="rounded-md border border-success/30 bg-success/[0.06] p-4">
              <div class="mb-3 flex items-center justify-between">
                <div class="text-2xs text-success">{{ t('tuner.yamlDiffStage') }}</div>
                <div class="flex items-center gap-2">
                  <button
                    class="inline-flex items-center gap-1.5 rounded-full border border-line px-3 py-1 text-2xs text-text-secondary hover:text-text-primary"
                    @click="copyDiff"
                  >
                    <Copy :size="11" :stroke-width="1.6" />
                    <span>{{ t('tuner.copy') }}</span>
                  </button>
                  <button
                    class="inline-flex items-center gap-1.5 rounded-full bg-text-primary px-3 py-1 text-2xs text-graphite-deeper"
                    @click="downloadDiff"
                  >
                    <Download :size="11" :stroke-width="1.6" />
                    <span>{{ t('tuner.download') }}</span>
                  </button>
                </div>
              </div>
              <pre class="overflow-x-auto rounded bg-graphite-deeper p-3 font-mono text-3xs leading-relaxed text-text-primary">{{ applyResult.yamlDiff }}</pre>
            </div>
          </section>
        </template>

        <div
          v-else
          class="rounded-2xl border border-dashed border-line p-10 text-center"
        >
          <Sliders :size="22" :stroke-width="1.4" class="mx-auto text-text-muted" />
          <div class="mt-2 text-2xs text-text-muted">
            {{ t('tuner.emptyPre') }}<span class="text-accent">{{ t('tuner.runSearch') }}</span>
          </div>
        </div>
      </template>
    </main>
  </div>
</template>
