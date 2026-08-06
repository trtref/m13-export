<!--
  R5.14 — RecommendationsList UI.

  Renders the live recommendations stream from `/api/awareness/recommend`,
  sorted critical → warning → info by the backend. Each card shows the
  rule_id, severity, title, rationale, and a one-button "Action" link
  (e.g. "record_violation", "switch_gnc_backup") so the operator can drill into the
  suggested next step.

  The card severity tones come from `SEVERITY_TONE` in the API client —
  no UI-side severity mapping (Rule #1).

  @req SR-REC-002 SR-REC-004 SR-AWARE-001
-->
<script setup lang="ts">
import { SEVERITY_TONE, type Recommendation } from "../../api/awareness";
import { useI18n } from "@/i18n/useI18n";

const { t } = useI18n();

interface Props {
  recommendations: Recommendation[];
  /** When true, show a centered placeholder + spinner. */
  loading?: boolean;
  /** Optional click handler — emitted with the rule_id + action label. */
  onAction?: (rec: Recommendation) => void;
}
const props = withDefaults(defineProps<Props>(), { loading: false });

function emitAction(rec: Recommendation): void {
  props.onAction?.(rec);
}
</script>

<template>
  <section
    class="rec-list rounded-lg border border-zinc-200 bg-white p-4 shadow-sm dark:border-zinc-700 dark:bg-zinc-900"
    :aria-label="t('recList.aria')"
  >
    <header class="mb-3 flex items-center justify-between">
      <h2 class="text-lg font-semibold">{{ t("recList.title") }}</h2>
      <span class="text-xs text-zinc-500">
        {{ t("recList.items", { n: props.recommendations.length }) }}
      </span>
    </header>

    <div
      v-if="props.loading && !props.recommendations.length"
      class="flex items-center justify-center py-8 text-xs text-zinc-400"
    >
      {{ t("recList.polling") }}
    </div>

    <p
      v-else-if="!props.recommendations.length"
      class="rounded border border-emerald-300 bg-emerald-50 p-3 text-sm text-emerald-800"
    >
      {{ t("recList.nominal") }}
    </p>

    <ul v-else class="space-y-2" role="list">
      <li
        v-for="rec in props.recommendations"
        :key="rec.rule_id"
        :class="[
          'rounded border-l-4 px-3 py-2 transition',
          SEVERITY_TONE[rec.severity],
        ]"
      >
        <div class="flex items-center justify-between gap-2">
          <h3 class="text-sm font-semibold">
            <span class="mr-2 font-mono text-xs opacity-70">
              {{ rec.rule_id }}
            </span>
            {{ rec.title }}
          </h3>
          <span
            class="rounded bg-white/60 px-2 py-0.5 text-xs uppercase tracking-wide"
            :class="{
              'text-red-700': rec.severity === 'critical',
              'text-amber-700': rec.severity === 'warning',
              'text-sky-700': rec.severity === 'info',
            }"
          >
            {{ rec.severity }}
          </span>
        </div>
        <p class="mt-1 text-xs leading-relaxed opacity-80">
          {{ rec.rationale }}
        </p>
        <div v-if="rec.action" class="mt-2">
          <button
            class="rounded border px-3 py-1 text-xs font-medium hover:bg-white/60"
            @click="emitAction(rec)"
          >
            {{ rec.action }} →
          </button>
        </div>
      </li>
    </ul>
  </section>
</template>
