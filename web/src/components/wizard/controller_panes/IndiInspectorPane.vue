<script setup lang="ts">
/**
 * R3.3.9 — INDI control-effectiveness inspector.
 *
 * Editable 3×3 matrix G(x) with live SVD report.  Highlights the
 * condition number with a traffic-light badge so the operator sees
 * immediately whether the matrix is invertible enough for INDI to be
 * numerically stable.
 *
 * Backend-First: the SVD + damped-pseudo-inverse are computed in
 * ``py_glue/m13_py/server/controls_preview.py``.  The UI is read-only
 * about the math.
 *
 * @req SR-UX-CTL-PREVIEW-001
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useDebounceFn } from '@vueuse/core'

import {
  INDI_DEFAULT_REQUEST,
  previewIndi,
  type IndiPreviewRequest,
  type IndiPreviewResponse,
} from '@/api/controlsPreview'
import PreviewOnlyNotice from './PreviewOnlyNotice.vue'
import { t } from '@/i18n/useI18n'

// ─── State ──────────────────────────────────────────────────────────────

const matrix = ref<number[][]>([
  [1, 0, 0],
  [0, 1, 0],
  [0, 0, 1],
])
const damping = ref(0.001)

const loading = ref(false)
const error = ref<string | null>(null)
const result = ref<IndiPreviewResponse | null>(null)

const requestBody = computed<IndiPreviewRequest>(() => ({
  G: matrix.value.map((r) => r.slice()),
  g_pinv_damping: damping.value,
}))

async function refresh(): Promise<void> {
  loading.value = true
  error.value = null
  try {
    result.value = await previewIndi(requestBody.value)
  } catch (e: unknown) {
    error.value =
      (e as { response?: { data?: { detail?: unknown } } })?.response?.data
        ?.detail?.toString?.() ?? (e as Error)?.message ?? 'preview failed'
    result.value = null
  } finally {
    loading.value = false
  }
}

const refreshDebounced = useDebounceFn(refresh, 200)

watch(matrix, () => void refreshDebounced(), { deep: true })
watch(damping, () => void refreshDebounced())

onMounted(() => {
  matrix.value = INDI_DEFAULT_REQUEST.G.map((r) => r.slice())
  damping.value = INDI_DEFAULT_REQUEST.g_pinv_damping ?? 0.001
  void refresh()
})

// ─── Badge ─────────────────────────────────────────────────────────────

const badge = computed(() => {
  if (!result.value) return { text: t('indiPane.badgeNone'), cls: 'bg-slate-700/40 text-slate-300' }
  const inv = result.value.invertibility
  if (inv === 'good')
    return { text: t('indiPane.badgeGood'), cls: 'bg-emerald-600/30 text-emerald-200' }
  if (inv === 'warning')
    return { text: t('indiPane.badgeWarning'), cls: 'bg-amber-600/30 text-amber-200' }
  return { text: t('indiPane.badgeCritical'), cls: 'bg-rose-600/30 text-rose-200' }
})

function setMatrixCell(i: number, j: number, value: string): void {
  const next = matrix.value.map((row) => row.slice())
  next[i][j] = Number.parseFloat(value)
  if (!Number.isFinite(next[i][j])) next[i][j] = 0
  matrix.value = next
}

function presetIdentity(): void {
  matrix.value = [
    [1, 0, 0],
    [0, 1, 0],
    [0, 0, 1],
  ]
}

function presetSingular(): void {
  // Deliberately near-singular so the operator can see the warning band.
  matrix.value = [
    [1, 0.5, 0.5],
    [0.5, 0.25, 0.25],
    [0.5, 0.25, 0.25],
  ]
}
</script>

<template>
  <section
    class="rounded-md border border-slate-700 bg-slate-900/40 p-4"
    data-testid="indi-inspector-pane"
  >
    <PreviewOnlyNotice />
    <header class="mb-3 flex items-center justify-between">
      <h3 class="text-sm font-semibold tracking-wide text-slate-200">
        {{ t('indiPane.title') }}
      </h3>
      <span
        class="rounded px-2 py-0.5 text-xs"
        :class="badge.cls"
        data-testid="indi-invertibility-badge"
      >
        {{ badge.text }}
      </span>
    </header>

    <div class="grid grid-cols-1 gap-4 md:grid-cols-2">
      <div>
        <div class="mb-2 flex items-center gap-2 text-xs">
          <span class="text-slate-400">{{ t('indiPane.presets') }}</span>
          <button
            type="button"
            class="rounded bg-slate-700 px-2 py-0.5 text-slate-200 hover:bg-slate-600"
            data-testid="indi-preset-identity"
            @click="presetIdentity"
          >
            {{ t('indiPane.identity') }}
          </button>
          <button
            type="button"
            class="rounded bg-slate-700 px-2 py-0.5 text-slate-200 hover:bg-slate-600"
            data-testid="indi-preset-singular"
            @click="presetSingular"
          >
            {{ t('indiPane.nearSingular') }}
          </button>
        </div>

        <table
          class="w-full text-center font-mono text-sm"
          data-testid="indi-matrix-editor"
        >
          <tbody>
            <tr v-for="i in [0, 1, 2]" :key="i">
              <td v-for="j in [0, 1, 2]" :key="`${i}-${j}`" class="p-1">
                <input
                  :value="matrix[i][j]"
                  type="number"
                  step="0.05"
                  class="w-16 rounded border border-slate-600 bg-slate-800 px-1 py-0.5 text-center text-slate-100"
                  :data-testid="`indi-cell-${i}-${j}`"
                  @input="(e) => setMatrixCell(i, j, (e.target as HTMLInputElement).value)"
                />
              </td>
            </tr>
          </tbody>
        </table>

        <label class="mt-3 block text-sm">
          <span class="mb-1 flex items-center justify-between text-slate-300">
            {{ t('indiPane.damping') }}
            <code class="font-mono text-slate-400">{{ damping.toFixed(4) }}</code>
          </span>
          <input
            v-model.number="damping"
            type="range"
            min="0"
            max="0.1"
            step="0.0005"
            class="w-full"
            data-testid="indi-damping-slider"
          />
        </label>

        <p v-if="error" class="mt-2 text-xs text-rose-300">{{ error }}</p>
      </div>

      <div class="space-y-2 text-xs">
        <div class="rounded border border-slate-700 bg-slate-800/40 p-2">
          <div class="mb-1 text-slate-400">{{ t('indiPane.singularValues') }}</div>
          <ol
            class="font-mono text-slate-200"
            data-testid="indi-singular-values"
          >
            <li v-for="(s, i) in result?.singular_values ?? []" :key="i">
              σ<sub>{{ i + 1 }}</sub> = {{ s.toFixed(4) }}
            </li>
          </ol>
        </div>
        <div class="rounded border border-slate-700 bg-slate-800/40 p-2">
          <div class="text-slate-400">{{ t('indiPane.conditionNumber') }}</div>
          <div
            class="font-mono text-lg"
            :class="
              result?.invertibility === 'good'
                ? 'text-emerald-300'
                : result?.invertibility === 'warning'
                  ? 'text-amber-300'
                  : 'text-rose-300'
            "
            data-testid="indi-condition-number"
          >
            {{ result?.condition_number?.toFixed(2) ?? '—' }}
          </div>
          <div class="mt-1 text-[10px] text-slate-500">
            {{ t('indiPane.conditionHint') }}
          </div>
        </div>
        <div class="rounded border border-slate-700 bg-slate-800/40 p-2">
          <div class="text-slate-400">{{ t('indiPane.rank') }}</div>
          <div class="font-mono text-slate-200" data-testid="indi-rank">
            {{ result?.rank ?? '—' }} / 3
          </div>
        </div>
      </div>
    </div>
  </section>
</template>
