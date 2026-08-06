<script setup lang="ts">
/**
 * J-GNC-UI-05 §5.12 — operator alert hierarchy.
 *
 * Renders the severity-ordered alert list derived by `deriveGncAlertHierarchy`
 * from already-published run evidence. Each alert shows its severity as TEXT +
 * glyph (never colour alone, acceptance #12/#7), plus the value / limit / source
 * / time that make it explainable (acceptance: "every warning explainable from
 * value, limit and source"). Presentational only — takes the list as a prop
 * (Rule #22).
 *
 * @req Rule #22 Rule #36 Rule #94
 */
import { computed } from "vue";

import { t } from "@/i18n/useI18n";
import type { GncAlert, GncAlertSeverity } from "@/lib/gncAlertHierarchy";

const props = defineProps<{
  alerts: readonly GncAlert[];
  /** Inspector body omits duplicate outer card/header chrome. */
  embedded?: boolean;
}>();

// J-GNC-UI-05 §5.8 — clicking an alert with a timestamp navigates the cursor
// to that time so the operator reaches the evidence directly.
const emit = defineEmits<{
  (event: "alertActivate", alert: GncAlert): void;
}>();

function onAlertActivate(alert: GncAlert): void {
  emit("alertActivate", alert);
}

const hasAlerts = computed<boolean>(() => props.alerts.length > 0);

const SEVERITY_GLYPH: Record<GncAlertSeverity, string> = {
  failure: "✕",
  violation: "▲",
  warning: "!",
  advisory: "ℹ",
  info: "·",
};

const SEVERITY_CLASS: Record<GncAlertSeverity, string> = {
  failure: "border-danger/55 text-danger",
  violation: "border-orange-400/55 text-orange-300",
  warning: "border-amber-400/55 text-amber-300",
  advisory: "border-accent/45 text-accent",
  info: "border-line/55 text-text-muted",
};

function severityLabel(alert: GncAlert): string {
  return t(`gncLiveLab.alertHierarchy.severity.${alert.severity}`);
}

function valueText(alert: GncAlert): string | null {
  if (alert.value === null || !Number.isFinite(alert.value)) return null;
  const unit = alert.unit ? ` ${alert.unit}` : "";
  const limit =
    alert.limit !== null && Number.isFinite(alert.limit)
      ? ` / ${t("gncLiveLab.alertHierarchy.limitLabel")} ${alert.limit}${
          alert.unit ? ` ${alert.unit}` : ""
        }`
      : "";
  return `${alert.value}${unit}${limit}`;
}
</script>

<template>
  <section
    :class="
      embedded
        ? 'p-3'
        : 'rounded-md border border-line/60 bg-graphite-surface/40 p-3'
    "
    :data-presentation="embedded ? 'embedded' : 'full'"
    data-rule94-surface="alert-hierarchy"
    data-testid="gnc-alert-hierarchy"
    :aria-labelledby="embedded ? undefined : 'gnc-alert-hierarchy-title'"
  >
    <header
      v-if="!embedded"
      class="mb-2 flex items-baseline justify-between gap-2"
    >
      <h4
        id="gnc-alert-hierarchy-title"
        class="font-display text-xs font-medium text-text-primary"
      >
        {{ t("gncLiveLab.alertHierarchy.title") }}
      </h4>
      <span
        v-if="hasAlerts"
        class="font-mono text-3xs tabular-nums text-text-muted"
        data-testid="gnc-alert-count"
      >
        {{ alerts.length }}
      </span>
    </header>

    <p
      v-if="!hasAlerts"
      class="text-2xs text-text-muted"
      data-testid="gnc-alert-empty"
    >
      {{ t("gncLiveLab.alertHierarchy.empty") }}
    </p>

    <ul
      v-else
      class="flex flex-col gap-1.5"
      data-testid="gnc-alert-list"
      aria-live="polite"
    >
      <li
        v-for="alert in alerts"
        :key="alert.id"
        class="rounded border px-2 py-1.5 transition-colors"
        :class="[
          SEVERITY_CLASS[alert.severity],
          alert.timeS !== null ? 'cursor-pointer hover:bg-line/20' : '',
        ]"
        :data-alert-id="alert.id"
        :data-severity="alert.severity"
        :data-code="alert.code"
        :role="alert.timeS !== null ? 'button' : undefined"
        :tabindex="alert.timeS !== null ? 0 : undefined"
        @click="onAlertActivate(alert)"
        @keydown.enter="onAlertActivate(alert)"
        @keydown.space.prevent="onAlertActivate(alert)"
      >
        <div class="flex items-center gap-1.5">
          <span
            class="inline-flex h-4 w-4 shrink-0 items-center justify-center border font-mono text-[9px] font-semibold"
            :class="SEVERITY_CLASS[alert.severity]"
            aria-hidden="true"
          >
            {{ SEVERITY_GLYPH[alert.severity] }}
          </span>
          <span
            class="text-[9px] font-semibold uppercase tracking-wide"
            data-testid="gnc-alert-severity-label"
          >
            {{ severityLabel(alert) }}
          </span>
          <span
            v-if="alert.timeS !== null && Number.isFinite(alert.timeS)"
            class="ml-auto font-mono text-[8px] tabular-nums text-text-tertiary"
            data-testid="gnc-alert-time"
          >
            {{
              t("gncLiveLab.alertHierarchy.atTime", {
                time: alert.timeS.toFixed(3),
              })
            }}
          </span>
        </div>

        <p
          class="mt-1 text-[10px] leading-snug text-text-secondary"
          data-testid="gnc-alert-message"
        >
          {{ alert.message }}
        </p>

        <p
          v-if="valueText(alert)"
          class="mt-0.5 font-mono text-[9px] tabular-nums text-text-primary"
          data-testid="gnc-alert-value"
        >
          {{ valueText(alert) }}
        </p>

        <p
          class="mt-0.5 font-mono text-[8px] text-text-tertiary"
          data-testid="gnc-alert-source"
        >
          {{ t("gncLiveLab.alertHierarchy.sourceLabel") }}: {{ alert.source }}
        </p>
      </li>
    </ul>
  </section>
</template>
