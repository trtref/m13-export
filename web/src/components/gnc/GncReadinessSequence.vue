<script setup lang="ts">
/**
 * J-GNC-UI-05 §5.10 — readiness sequence (pre-run gates).
 *
 * Renders the 8 readiness conditions derived by `deriveReadinessSequence`. Each
 * gate shows pass/fail/unavailable/pending as TEXT + glyph (never colour alone,
 * acceptance #7/#22). When a gate fails, the recovery action tells the operator
 * what to do next (plan §5.10). There is no decorative countdown — only boolean
 * conditions (plan §3.21).
 *
 * Presentational only — takes the list as a prop (Rule #22).
 *
 * @req Rule #22 Rule #36 Rule #94
 */
import { computed } from "vue";

import { t } from "@/i18n/useI18n";
import type { GncReadinessFact, GncReadinessState } from "@/types/gncOperatorInterface";

const props = defineProps<{
  gates: readonly GncReadinessFact[];
}>();

const allPass = computed(() => props.gates.every((g) => g.state === "pass"));

const STATE_GLYPH: Record<GncReadinessState, string> = {
  pass: "✓",
  fail: "✕",
  unavailable: "—",
  pending: "⏳",
};

const STATE_CLASS: Record<GncReadinessState, string> = {
  pass: "border-emerald-500/45 text-emerald-300",
  fail: "border-danger/55 text-danger",
  unavailable: "border-line/50 text-text-muted",
  pending: "border-amber-400/50 text-amber-300",
};

function stateLabel(state: GncReadinessState): string {
  return t(`gncLiveLab.readinessSequence.state.${state}`);
}

function gateLabel(gate: GncReadinessFact): string {
  return t(`gncLiveLab.readinessSequence.gate.${gate.id}`);
}
</script>

<template>
  <section
    class="rounded-md border border-line/60 bg-graphite-surface/40 p-3"
    data-rule94-surface="readiness-sequence"
    data-testid="gnc-readiness-sequence"
    aria-labelledby="gnc-readiness-title"
  >
    <header class="mb-2 flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
      <h4
        id="gnc-readiness-title"
        class="font-display text-xs font-medium text-text-primary"
      >
        {{ t("gncLiveLab.readinessSequence.title") }}
      </h4>
      <span
        class="text-3xs"
        :class="allPass ? 'text-emerald-300' : 'text-text-muted'"
        data-testid="gnc-readiness-aggregate"
        role="status"
        aria-live="polite"
      >
        {{ allPass
          ? t("gncLiveLab.readinessSequence.allPass")
          : t("gncLiveLab.readinessSequence.notReady")
        }}
      </span>
    </header>

    <ol
      class="flex flex-col gap-1"
      data-testid="gnc-readiness-list"
    >
      <li
        v-for="gate in gates"
        :key="gate.id"
        class="flex items-start gap-2 rounded border px-2 py-1.5"
        :class="STATE_CLASS[gate.state]"
        :data-gate="gate.id"
        :data-state="gate.state"
      >
        <span
          class="mt-0.5 inline-flex h-4 w-4 shrink-0 items-center justify-center border font-mono text-[9px] font-semibold"
          :class="STATE_CLASS[gate.state]"
          aria-hidden="true"
        >
          {{ STATE_GLYPH[gate.state] }}
        </span>

        <div class="min-w-0 flex-1">
          <div class="flex items-baseline gap-2">
            <span class="text-[11px] font-medium text-text-primary">
              {{ gateLabel(gate) }}
            </span>
            <span
              class="text-[9px] font-semibold uppercase tracking-wide"
              data-testid="gnc-readiness-state-label"
            >
              {{ stateLabel(gate.state) }}
            </span>
          </div>
          <p
            class="mt-0.5 text-[10px] leading-snug text-text-secondary"
            data-testid="gnc-readiness-reason"
          >
            {{ gate.reason }}
          </p>
          <p
            v-if="gate.recoveryAction"
            class="mt-0.5 text-[10px] leading-snug text-text-muted"
            data-testid="gnc-readiness-recovery"
          >
            ↳ {{ gate.recoveryAction }}
          </p>
        </div>
      </li>
    </ol>
  </section>
</template>
