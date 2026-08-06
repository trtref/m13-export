<script setup lang="ts">
/**
 * J-RAG Phase 4 (2026-06-27) — Risk Aggregator View.
 *
 * Presents the server-computed risk assessment on a mandatory
 * pre-flight screen. The operator must acknowledge every
 * CONDITIONAL / NO-GO signal before the master acknowledgement
 * button is enabled.
 *
 * Per the plan's honest scope (Rule #38): the aggregator does NOT
 * block flight on NO-GO — it surfaces NO-GO and requires explicit
 * flight_director role-gated override.
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import {
  CheckCircle2, AlertTriangle, XCircle, Loader2, ExternalLink,
} from 'lucide-vue-next'
import {
  fetchRiskAssessment, acknowledgeRisk,
  type RiskAssessment, type RiskSignal,
} from '@/api/risk'

const route = useRoute()

const assessment = ref<RiskAssessment | null>(null)
const loading = ref(true)
const error = ref('')
const acknowledgedSignals = ref<Set<string>>(new Set())
const overrideReason = ref('')
const ackSubmitting = ref(false)
const ackComplete = ref(false)

const flightId = computed(() => route.params.flightId as string)

const conditionalSignals = computed(
  () => assessment.value?.signals.filter((s) => s.severity >= 25) ?? [],
)

const allConditionalAcked = computed(
  () => conditionalSignals.value.every((s) => acknowledgedSignals.value.has(s.name)),
)

const recommendationClass = computed(() => {
  if (!assessment.value) return ''
  switch (assessment.value.recommendation) {
    case 'GO': return 'text-success border-success/40 bg-success/[0.06]'
    case 'CONDITIONAL': return 'text-warning border-warning/40 bg-warning/[0.06]'
    case 'NO-GO': return 'text-danger border-danger/40 bg-danger/[0.06]'
    default: return ''
  }
})

const recommendationIcon = computed(() => {
  if (!assessment.value) return Loader2
  switch (assessment.value.recommendation) {
    case 'GO': return CheckCircle2
    case 'CONDITIONAL': return AlertTriangle
    case 'NO-GO': return XCircle
    default: return Loader2
  }
})

function toggleAck(signalName: string) {
  if (acknowledgedSignals.value.has(signalName)) {
    acknowledgedSignals.value.delete(signalName)
  } else {
    acknowledgedSignals.value.add(signalName)
  }
  // Trigger reactivity on Set mutation.
  acknowledgedSignals.value = new Set(acknowledgedSignals.value)
}

function severityClass(s: RiskSignal): string {
  if (s.severity >= 60) return 'text-danger'
  if (s.severity >= 25) return 'text-warning'
  return 'text-success'
}

function severityIcon(s: RiskSignal) {
  if (s.severity >= 60) return XCircle
  if (s.severity >= 25) return AlertTriangle
  return CheckCircle2
}

const canSubmitAck = computed(() => {
  if (!assessment.value || !allConditionalAcked.value) return false
  if (assessment.value.recommendation === 'NO-GO') {
    return overrideReason.value.trim().length > 0
  }
  return true
})

async function submitAcknowledgement() {
  if (!assessment.value || !canSubmitAck.value) return
  ackSubmitting.value = true
  try {
    // Compute a simple hash representation for the server (the actual
    // SHA-256 is server-side; the client sends the assessment fields
    // and the server re-derives the hash).
    await acknowledgeRisk(flightId.value, {
      assessment_hash: `${assessment.value.risk_index}:${assessment.value.signals.map((s) => s.severity).join(',')}`,
      recommendation: assessment.value.recommendation,
      signals_acknowledged: Array.from(acknowledgedSignals.value),
      override_to_proceed_on_no_go: assessment.value.recommendation === 'NO-GO',
      override_reason: overrideReason.value.trim() || null,
    })
    ackComplete.value = true
  } catch (e: unknown) {
    error.value = (e as Error).message
  } finally {
    ackSubmitting.value = false
  }
}

onMounted(async () => {
  try {
    assessment.value = await fetchRiskAssessment(flightId.value)
  } catch (e: unknown) {
    error.value = (e as Error).message
  } finally {
    loading.value = false
  }
})
</script>

<template>
  <div class="mx-auto max-w-4xl space-y-8 px-6 pb-24 pt-24">
    <header class="space-y-3">
      <div class="text-2xs text-text-muted">RISK ASSESSMENT</div>
      <h1
        class="font-display font-light tracking-tighter text-text-primary"
        style="font-size: clamp(1.6rem, 3vw, 2.2rem); letter-spacing: -0.025em;"
      >
        Flight Risk Aggregator
      </h1>
      <p class="max-w-md text-sm font-light leading-relaxed text-text-secondary">
        Server-computed aggregate of 8 independent signals. The operator
        must acknowledge every CONDITIONAL or NO-GO signal before proceeding
        to Stage 8.3 sign.
      </p>
    </header>

    <!-- Loading -->
    <div v-if="loading" class="flex items-center gap-2 text-2xs text-text-muted">
      <Loader2 :size="14" :stroke-width="1.6" class="animate-spin" />
      Computing risk assessment…
    </div>

    <!-- Error -->
    <div v-else-if="error" class="rounded-md border border-danger/30 bg-danger/[0.06] p-4 text-2xs text-danger">
      {{ error }}
    </div>

    <!-- Assessment -->
    <template v-else-if="assessment">
      <!-- Recommendation banner -->
      <div
        data-testid="risk-recommendation-banner"
        class="rounded-lg border p-6"
        :class="recommendationClass"
      >
        <div class="flex items-center gap-3">
          <component :is="recommendationIcon" :size="24" :stroke-width="1.8" />
          <div>
            <div class="text-2xs uppercase tracking-wider opacity-70">Recommendation</div>
            <div class="font-display text-3xl font-light">{{ assessment.recommendation }}</div>
          </div>
          <div class="ml-auto text-right">
            <div class="text-2xs uppercase tracking-wider opacity-70">Risk Index</div>
            <div class="font-display text-3xl font-light tabular-nums">{{ assessment.risk_index }}</div>
          </div>
        </div>
      </div>

      <!-- Signals -->
      <section class="space-y-2">
        <div class="text-2xs text-text-muted">Signals ({{ assessment.signals.length }})</div>
        <div
          v-for="signal in assessment.signals"
          :key="signal.name"
          data-testid="risk-signal-row"
          class="flex items-center gap-3 rounded-md border border-line bg-graphite-surface/30 px-4 py-3"
        >
          <component :is="severityIcon(signal)" :size="14" :stroke-width="1.8" :class="severityClass(signal)" />
          <div class="flex-1 min-w-0">
            <div class="flex items-baseline justify-between gap-2">
              <span class="font-mono text-2xs text-text-secondary">{{ signal.name }}</span>
              <span class="font-mono text-2xs tabular-nums" :class="severityClass(signal)">({{ signal.severity }})</span>
            </div>
            <p class="mt-0.5 text-3xs text-text-muted">{{ signal.detail }}</p>
          </div>
          <!-- Per-signal ack for CONDITIONAL/NO-GO -->
          <button
            v-if="signal.severity >= 25"
            class="shrink-0 rounded-md border px-2 py-1 text-3xs transition-colors"
            :class="
              acknowledgedSignals.has(signal.name)
                ? 'border-success/40 bg-success/[0.06] text-success'
                : 'border-line text-text-muted hover:border-text-muted'
            "
            @click="toggleAck(signal.name)"
          >
            {{ acknowledgedSignals.has(signal.name) ? '✓ Acked' : 'Ack' }}
          </button>
          <!-- Deep-link -->
          <a
            v-if="signal.link"
            :href="signal.link"
            class="shrink-0 text-text-muted hover:text-text-primary"
          >
            <ExternalLink :size="11" :stroke-width="1.6" />
          </a>
        </div>
      </section>

      <!-- Acknowledgement -->
      <section v-if="!ackComplete" class="space-y-4 border-t border-line pt-6">
        <div class="text-2xs text-text-muted">Operator Acknowledgement</div>

        <!-- NO-GO override -->
        <div v-if="assessment.recommendation === 'NO-GO'" class="space-y-2">
          <label class="block space-y-1.5">
            <div class="text-2xs text-danger">
              Override reason (required to proceed on NO-GO)
            </div>
            <textarea
              v-model="overrideReason"
              rows="2"
              class="w-full rounded-md border border-danger/30 bg-danger/[0.04] px-3 py-2 text-2xs text-text-primary focus:border-danger focus:outline-none"
              placeholder="Explain why the operator is overriding the NO-GO recommendation…"
            />
          </label>
        </div>

        <button
          data-testid="risk-submit-ack"
          class="w-full rounded-full px-6 py-3 text-2xs font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-30"
          :class="
            canSubmitAck
              ? 'bg-text-primary text-graphite-deeper'
              : 'bg-graphite-surface/40 text-text-muted'
          "
          :disabled="!canSubmitAck || ackSubmitting"
          @click="submitAcknowledgement"
        >
          {{ ackSubmitting ? 'Recording…' : `Acknowledge ${assessment.recommendation} + Proceed` }}
        </button>
        <p v-if="!allConditionalAcked && conditionalSignals.length > 0" class="text-center text-3xs text-text-muted">
          Acknowledge every CONDITIONAL / NO-GO signal above ({{ acknowledgedSignals.size }}/{{ conditionalSignals.length }} acked).
        </p>
      </section>

      <!-- Ack complete -->
      <section v-else class="rounded-lg border border-success/40 bg-success/[0.06] p-4 text-2xs text-success">
        <div class="flex items-center gap-2">
          <CheckCircle2 :size="16" :stroke-width="1.8" />
          <span class="font-medium">Risk assessment acknowledged. Proceed to Stage 8.3 sign.</span>
        </div>
      </section>
    </template>
  </div>
</template>
