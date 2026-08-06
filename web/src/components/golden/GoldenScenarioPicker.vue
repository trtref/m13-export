<script setup lang="ts">
/**
 * GoldenScenarioPicker — drop-down sourced from ``/api/golden/scenarios``.
 *
 * Phase 11 J-11.4.6. Used by:
 *   • Stage 5.2 SuiteRunner (Differential suite picker)
 *   • GcsCompareView (overlay reference picker)
 *
 * Emits ``update:modelValue`` so the parent can reactively bind via ``v-model``.
 * The list is fetched once on mount; failures surface inline rather than via
 * toast so the picker degrades gracefully when the manifest is missing.
 */
import { computed, onMounted, ref, watch } from 'vue'
import {
  fetchGoldenScenarios,
  type GoldenScenarioSummary,
} from '@/api/golden'
import { useI18n } from '@/i18n/useI18n'

const { t } = useI18n()

const props = defineProps<{
  /** Currently-selected scenario_id (null = no selection). */
  modelValue: string | null
  /** Optional rocket id filter — show only scenarios for this rocket. */
  rocketId?: string | null
  /** Compact label/test-id suffix (multiple pickers can co-exist). */
  testIdSuffix?: string
}>()

const emit = defineEmits<{
  'update:modelValue': [value: string | null]
  'scenario-picked': [summary: GoldenScenarioSummary]
}>()

const scenarios = ref<GoldenScenarioSummary[]>([])
const loading = ref(false)
const errorMsg = ref<string | null>(null)

async function load() {
  loading.value = true
  errorMsg.value = null
  try {
    const out = await fetchGoldenScenarios()
    scenarios.value = out.scenarios
  } catch (e) {
    errorMsg.value = e instanceof Error ? e.message : String(e)
  } finally {
    loading.value = false
  }
}
onMounted(load)

const visibleScenarios = computed<GoldenScenarioSummary[]>(() => {
  if (!props.rocketId) return scenarios.value
  return scenarios.value.filter((s) => s.rocket_id === props.rocketId)
})

watch(visibleScenarios, (next) => {
  // If the current selection vanished after a filter change, surface that
  // by clearing it; otherwise leave the operator's choice alone.
  if (props.modelValue && !next.some((s) => s.scenario_id === props.modelValue)) {
    emit('update:modelValue', null)
  }
})

function onChange(ev: Event) {
  const target = ev.target as HTMLSelectElement
  const value = target.value || null
  emit('update:modelValue', value)
  if (value) {
    const picked = visibleScenarios.value.find((s) => s.scenario_id === value)
    if (picked) emit('scenario-picked', picked)
  }
}

const testId = computed(() =>
  props.testIdSuffix
    ? `golden-scenario-picker-${props.testIdSuffix}`
    : 'golden-scenario-picker',
)
</script>

<template>
  <div class="space-y-1.5">
    <label
      class="text-2xs text-text-muted"
    >
      {{ t('goldenPicker.label') }}
    </label>
    <select
      :value="modelValue ?? ''"
      :disabled="loading || !!errorMsg"
      :data-testid="testId"
      :aria-label="t('goldenPicker.aria')"
      class="w-full border-0 border-b border-line bg-transparent px-0 py-1.5 font-mono text-2xs text-text-secondary focus:border-accent focus:outline-none focus:ring-0 disabled:cursor-not-allowed disabled:opacity-40"
      @change="onChange"
    >
      <option v-if="loading" value="" disabled>
        {{ t('goldenPicker.loading') }}
      </option>
      <option v-else-if="errorMsg" value="" disabled>
        {{ t('goldenPicker.unavailable') }}
      </option>
      <option v-else-if="visibleScenarios.length === 0" value="" disabled>
        {{ t('goldenPicker.none') }}
      </option>
      <template v-else>
        <option value="">{{ t('goldenPicker.pick') }}</option>
        <option
          v-for="s in visibleScenarios"
          :key="s.scenario_id"
          :value="s.scenario_id"
        >
          {{ t('goldenPicker.option', { id: s.scenario_id, m: s.achieved_apogee_m.toFixed(0) }) }}
        </option>
      </template>
    </select>
    <p
      v-if="errorMsg"
      class="font-mono text-3xs text-danger"
      data-testid="golden-picker-error"
    >
      {{ errorMsg }}
    </p>
  </div>
</template>
