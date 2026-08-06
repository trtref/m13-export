<script setup lang="ts">
import { computed } from 'vue'

import { useI18n } from '@/i18n/useI18n'
import type { TargetAccuracyRingView } from '@/lib/targetAccuracyRings'

const props = defineProps<{
  view: TargetAccuracyRingView
  variant?: 'overlay' | 'dock'
}>()

const { t } = useI18n()

function metres(value: number | null): string {
  if (value === null) return t('missionMap.targetRingsUnavailable')
  return `${Number.isInteger(value) ? value.toFixed(0) : String(value)} m`
}

const physicalVerdict = computed(() =>
  props.view.physicalHit === null
    ? t('missionMap.verdictNotEvaluated')
    : props.view.physicalHit
      ? t('missionMap.physicalVerdictHit')
      : t('missionMap.physicalVerdictMiss'),
)

const accuracyVerdict = computed(() =>
  props.view.accuracyGatePassed === null
    ? t('missionMap.verdictNotEvaluated')
    : props.view.accuracyGatePassed
      ? t('missionMap.accuracyVerdictPass')
      : t('missionMap.accuracyVerdictFail'),
)
</script>

<template>
  <aside
    class="overflow-hidden rounded-md border border-line/80 bg-[#071216]/92 text-start shadow-xl backdrop-blur"
    :class="
      props.variant === 'dock'
        ? 'pointer-events-auto relative grid w-full max-w-none sm:grid-cols-[minmax(12rem,.55fr)_minmax(0,1fr)]'
        : 'pointer-events-none absolute end-3 top-16 z-20 w-[calc(100%-1.5rem)] max-w-[278px]'
    "
    data-testid="simulation-target-rings-readout"
    :data-layout-contract="
      props.variant === 'dock'
        ? 'reserved-preview-decision-dock'
        : 'component-local-overlay'
    "
    data-source="run-snapshot"
    :aria-label="t('missionMap.simulationRingsTitle')"
  >
    <header
      class="border-line/70 px-3 py-2"
      :class="
        props.variant === 'dock'
          ? 'border-b sm:border-b-0 sm:border-e'
          : 'border-b'
      "
    >
      <div class="text-[9px] uppercase tracking-[0.16em] text-accent">
        {{ t('missionMap.runSnapshotSource') }}
      </div>
      <div class="mt-0.5 text-xs font-medium text-text-primary">
        {{ t('missionMap.simulationRingsTitle') }}
      </div>
    </header>

    <div
      class="grid gap-1 p-2"
      :class="props.variant === 'dock' ? 'grid-cols-2' : ''"
    >
      <div
        class="grid min-w-0 grid-cols-[1.25rem_minmax(0,1fr)_auto] items-center gap-2 rounded px-2 py-1.5"
        data-testid="simulation-target-physical-row"
      >
        <span class="h-0 w-4 border-t-2 border-solid border-amber-400" aria-hidden="true" />
        <span class="min-w-0">
          <span class="block text-[10px] text-amber-200">{{ t('missionMap.targetRadiusLabel') }}</span>
          <span
            class="block text-[9px] leading-tight"
            :class="view.physicalHit === false ? 'text-danger' : view.physicalHit === true ? 'text-success' : 'text-text-muted'"
            data-testid="simulation-target-physical-verdict"
          >
            {{ physicalVerdict }}
          </span>
        </span>
        <strong class="font-mono text-[10px] font-normal tabular-nums text-text-primary" data-testid="simulation-target-radius-value">
          {{ metres(view.physicalRadiusM) }}
        </strong>
      </div>

      <div
        class="grid min-w-0 grid-cols-[1.25rem_minmax(0,1fr)_auto] items-center gap-2 rounded px-2 py-1.5"
        data-testid="simulation-target-accuracy-row"
      >
        <span class="h-0 w-4 border-t-2 border-dashed border-sky-400" aria-hidden="true" />
        <span class="min-w-0">
          <span class="block text-[10px] text-sky-200">{{ t('missionMap.targetCepLabel') }}</span>
          <span
            class="block text-[9px] leading-tight"
            :class="view.accuracyGatePassed === false ? 'text-danger' : view.accuracyGatePassed === true ? 'text-success' : 'text-text-muted'"
            data-testid="simulation-target-accuracy-verdict"
          >
            {{ accuracyVerdict }}
          </span>
        </span>
        <strong class="font-mono text-[10px] font-normal tabular-nums text-text-primary" data-testid="simulation-target-accuracy-value">
          {{ metres(view.requiredAccuracyRadiusM) }}
        </strong>
      </div>
    </div>
  </aside>
</template>
