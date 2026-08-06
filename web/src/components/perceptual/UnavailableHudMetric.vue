<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from '@/i18n/useI18n'

const { t } = useI18n()

const props = defineProps<{
  metric: string
  reason: string
  source: string
}>()

const accessibleLabel = computed(
  () =>
    `${props.metric}: ${t('hudOverlay.unavailable')}. ${props.reason}. ${props.source}`,
)
</script>

<template>
  <div
    class="flex min-h-24 flex-col justify-center rounded-md border border-line bg-graphite-deeper/40 px-3 py-2 font-mono"
    role="status"
    :aria-label="accessibleLabel"
    :data-metric="metric"
    data-metric-state="unavailable"
    data-testid="unavailable-hud-metric"
  >
    <div class="text-[10px] text-text-muted">
      {{ metric }}
    </div>
    <div class="mt-0.5 flex items-baseline gap-2">
      <span
        class="text-2xl leading-none text-text-muted"
        aria-hidden="true"
      >
        —
      </span>
      <span class="text-[10px] font-medium text-warning">
        {{ t('hudOverlay.unavailable') }}
      </span>
    </div>
    <div class="mt-1 text-[9px] leading-tight text-text-muted">
      {{ reason }}
    </div>
    <div class="mt-1 text-[8px] leading-tight text-text-muted">
      {{ source }}
    </div>
  </div>
</template>
