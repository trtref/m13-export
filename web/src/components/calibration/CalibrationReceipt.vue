<script setup lang="ts">
/**
 * Detailed Stage-9 proof that the board booted with the CAL record the
 * operator just wrote. A successful write is not enough: every expected
 * coefficient and the signing-key fingerprint must be available and match.
 */
import { computed } from 'vue'
import { AlertTriangle, CheckCircle2, Loader2, XCircle } from 'lucide-vue-next'
import type { CalLoadResultFrame } from '@/api/gcs'
import { deriveCalibrationReceiptVerdict } from '@/lib/calibrationReceipt'

const props = defineProps<{
  receipt: CalLoadResultFrame | null
  pushedGyroBias?: [number, number, number] | null
  pushedAccelBias?: [number, number, number] | null
  pushedMagHardIron?: [number, number, number] | null
  expectedFingerprint?: string | null
}>()

const verdict = computed(() => deriveCalibrationReceiptVerdict(props.receipt, {
  gyroBias: props.pushedGyroBias,
  accelBias: props.pushedAccelBias,
  magHardIron: props.pushedMagHardIron,
  fingerprint: props.expectedFingerprint,
}))
const comparisonState = computed(() => verdict.value.comparison)
const tone = computed(() => verdict.value.tone)
const headline = computed(() => verdict.value.headline)
const comparisonLabel = computed(() => verdict.value.comparisonLabel)
const failedDiagnostics = computed(() => (
  verdict.value.diagnostics.filter((diagnostic) => diagnostic.failingAxes.length > 0)
))

const toneClass = computed(() => ({
  success: 'border-success/40 bg-success/[0.06] text-success',
  warning: 'border-warning/40 bg-warning/[0.06] text-warning',
  danger: 'border-danger/40 bg-danger/[0.06] text-danger',
  muted: 'border-line bg-graphite-surface/20 text-text-muted',
}[tone.value]))

const icon = computed(() => {
  if (!props.receipt) return Loader2
  if (tone.value === 'success') return CheckCircle2
  if (tone.value === 'danger') return XCircle
  return AlertTriangle
})

function fmtVector(values: number[]): string {
  return `[${values.map((value) => Number.isFinite(value) ? value.toFixed(6) : String(value)).join(', ')}]`
}

function fmtDelta(values: number[]): string {
  return `[${values.map((value) => Number.isFinite(value) ? `${value >= 0 ? '+' : ''}${value.toFixed(6)}` : String(value)).join(', ')}]`
}

function fmtBootTime(timestampUs: number): string {
  if (!Number.isFinite(timestampUs)) return 'invalid timestamp'
  return `T+${(timestampUs / 1_000_000).toFixed(3)} s (${timestampUs} µs)`
}
</script>

<template>
  <article
    v-if="receipt"
    data-testid="cal-receipt"
    :data-comparison="comparisonState"
    class="space-y-4 rounded-lg border p-4"
    :class="toneClass"
    :role="tone === 'danger' ? 'alert' : 'status'"
    :aria-live="tone === 'danger' ? 'assertive' : 'polite'"
  >
    <header class="flex items-start gap-2.5">
      <component :is="icon" :size="16" :stroke-width="1.8" class="mt-0.5 shrink-0" />
      <div class="min-w-0">
        <h3 class="font-display text-sm font-medium">{{ headline }}</h3>
        <p class="mt-1 text-3xs text-text-muted">Board boot receipt · server replay enabled</p>
      </div>
    </header>

    <dl class="grid gap-x-5 gap-y-2 text-2xs sm:grid-cols-[minmax(9rem,0.7fr)_minmax(0,1.3fr)]">
      <dt class="text-text-muted">Boot acknowledgement</dt>
      <dd class="font-mono text-text-secondary">{{ fmtBootTime(receipt.boot_timestamp_us) }}</dd>
      <dt class="text-text-muted">Key fingerprint</dt>
      <dd class="break-all font-mono text-text-secondary">{{ receipt.cal_key_fingerprint || '—' }}</dd>
      <dt class="text-text-muted">BSP verifier</dt>
      <dd class="font-mono text-text-secondary">{{ receipt.bsp_verifier_name || '—' }}</dd>
      <template v-if="receipt.status === 'Ok'">
        <dt class="text-text-muted">Gyro applied bias</dt>
        <dd class="font-mono text-text-secondary">{{ fmtVector(receipt.gyro_applied_bias) }} rad/s</dd>
        <dt class="text-text-muted">Accel applied bias</dt>
        <dd class="font-mono text-text-secondary">{{ fmtVector(receipt.accel_applied_bias) }} m/s²</dd>
        <dt class="text-text-muted">Mag hard iron</dt>
        <dd class="font-mono text-text-secondary">{{ fmtVector(receipt.mag_applied_hard_iron) }} µT</dd>
        <dt class="text-text-muted">Match to pushed</dt>
        <dd :class="tone === 'success' ? 'text-success' : tone === 'danger' ? 'text-danger' : 'text-warning'">
          {{ comparisonLabel }}
        </dd>
      </template>
    </dl>

    <section
      v-if="failedDiagnostics.length > 0 || verdict.fingerprintMismatch"
      class="space-y-2 border-t border-current/20 pt-3"
      data-testid="cal-receipt-diagnostics"
      aria-label="Calibration mismatch diagnostics"
    >
      <div
        v-for="diagnostic in failedDiagnostics"
        :key="diagnostic.sensor"
        class="rounded-md border border-current/20 bg-graphite-deeper/25 p-3 text-3xs"
      >
        <div class="font-display text-2xs text-text-primary">
          {{ diagnostic.sensor }} · axes {{ diagnostic.failingAxes.join(', ') }} exceed ±{{ diagnostic.tolerance }} {{ diagnostic.unit }}
        </div>
        <div class="mt-2 grid gap-1 font-mono text-text-secondary sm:grid-cols-[5rem_1fr]">
          <span class="text-text-muted">expected</span><span>{{ fmtVector(diagnostic.expected) }}</span>
          <span class="text-text-muted">applied</span><span>{{ fmtVector(diagnostic.applied) }}</span>
          <span class="text-text-muted">delta</span><span>{{ fmtDelta(diagnostic.deltas) }}</span>
        </div>
      </div>
      <div
        v-if="verdict.fingerprintMismatch"
        class="rounded-md border border-danger/30 bg-danger/[0.05] p-3 text-3xs"
      >
        <div class="font-display text-2xs text-danger">Signing-key identity differs</div>
        <div class="mt-2 grid gap-1 font-mono text-text-secondary sm:grid-cols-[5rem_1fr]">
          <span class="text-text-muted">expected</span><span class="break-all">{{ expectedFingerprint || '—' }}</span>
          <span class="text-text-muted">applied</span><span class="break-all">{{ receipt.cal_key_fingerprint || '—' }}</span>
        </div>
      </div>
    </section>
  </article>

  <div
    v-else
    data-testid="cal-receipt-waiting"
    class="rounded-lg border border-line bg-graphite-surface/20 p-4 text-2xs text-text-muted"
    aria-live="polite"
  >
    <div class="flex items-center gap-2">
      <Loader2 :size="14" :stroke-width="1.6" class="animate-spin" />
      <span>Waiting for boot acknowledgement…</span>
    </div>
  </div>
</template>
