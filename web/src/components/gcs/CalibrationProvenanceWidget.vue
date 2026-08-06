<script setup lang="ts">
/**
 * J-CAR Phase 3 (2026-06-27) — GCS Calibration Provenance Widget.
 *
 * Compact (3-line) summary mounted on Cockpit/Live/Diagnostic header:
 *
 *   CAL: applied @ T-87s · fp:7c4a92f1 · monocypher · gyro_bias[-0.001, 0.003, 0.0008] ✓
 *
 * - Green check on the right when match holds.
 * - Amber warning on mismatch.
 * - Red banner when status != Ok.
 * - Muted "—" when no receipt yet (no flight / not booted).
 *
 * @req J-CAR Phase 3
 * @req HARDWARE_STAGE6_AUDIT §60
 */
import { computed } from 'vue'
import { CheckCircle2, XCircle, Fingerprint } from 'lucide-vue-next'
import type { CalLoadResultFrame } from '@/api/gcs'

const props = defineProps<{
  receipt: CalLoadResultFrame | null
}>()

type Tone = 'success' | 'warning' | 'danger' | 'muted'

const tone = computed<Tone>(() => {
  if (!props.receipt) return 'muted'
  switch (props.receipt.status) {
    case 'Ok': return 'success'
    default: return 'danger'
  }
})

const icon = computed(() => {
  switch (tone.value) {
    case 'success': return CheckCircle2
    case 'danger': return XCircle
    default: return Fingerprint
  }
})

const toneClass = computed(() => {
  switch (tone.value) {
    case 'success': return 'text-success'
    case 'danger': return 'text-danger'
    default: return 'text-text-muted'
  }
})

const borderClass = computed(() => {
  switch (tone.value) {
    case 'success': return 'border-success/30'
    case 'danger': return 'border-danger/30'
    default: return 'border-line'
  }
})

function fmtTime(us: number): string {
  return `T+${(us / 1_000_000).toFixed(1)}s`
}

function fmtBiasShort(b: number[]): string {
  return `[${b.map((v) => v.toFixed(4)).join(', ')}]`
}
</script>

<template>
  <div
    data-testid="cal-provenance-widget"
    class="inline-flex items-center gap-2 rounded-md border px-3 py-1.5 text-2xs"
    :class="borderClass"
  >
    <component :is="icon" :size="11" :stroke-width="1.6" :class="toneClass" />
    <span v-if="!receipt" class="text-text-muted">CAL: —</span>
    <template v-else>
      <span :class="toneClass" class="font-medium uppercase tracking-wider">
        {{ receipt.status === 'Ok' ? 'CAL APPLIED' : 'CAL ' + receipt.status }}
      </span>
      <span class="text-text-muted">·</span>
      <span class="font-mono text-text-secondary">{{ fmtTime(receipt.boot_timestamp_us) }}</span>
      <span class="text-text-muted">·</span>
      <span class="font-mono text-text-secondary">fp:{{ receipt.cal_key_fingerprint || '—' }}</span>
      <template v-if="receipt.status === 'Ok'">
        <span class="text-text-muted">·</span>
        <span class="font-mono text-text-secondary">gyro{{ fmtBiasShort(receipt.gyro_applied_bias) }}</span>
      </template>
    </template>
  </div>
</template>
