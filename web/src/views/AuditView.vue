<script setup lang="ts">
/**
 * Audit log view (DESIGN_VISION §13).
 *
 * Read-only ledger of every approval-gate event captured by the FastAPI
 * audit router. Filterable by stage; auto-refreshes when re-entered.
 */
import { computed, onMounted, ref } from "vue";
import {
  Loader2,
  RotateCw,
  FileClock,
  Filter,
  ShieldCheck,
  ShieldAlert,
  RefreshCw,
} from "lucide-vue-next";
import * as auditApi from "@/api/audit";
import { t } from "@/i18n/useI18n";
import type { AuditEntry, StageId } from "@/api/audit";

const entries = ref<AuditEntry[]>([]);
const loading = ref(false);
const error = ref<string | null>(null);
const stageFilter = ref<StageId | "">("");

const STAGES: { id: StageId; labelKey: string }[] = [
  { id: "vehicle", labelKey: "pipeline.stages.vehicle.title" },
  { id: "mission", labelKey: "pipeline.stages.mission.title" },
  { id: "gnc", labelKey: "pipeline.stages.gnc.title" },
  { id: "simulate", labelKey: "pipeline.stages.simulate.title" },
  { id: "verify", labelKey: "pipeline.stages.verify.title" },
  { id: "hardware", labelKey: "pipeline.stages.hardware.title" },
  { id: "validate", labelKey: "pipeline.stages.validate.title" },
  { id: "burn", labelKey: "pipeline.stages.burn.title" },
  { id: "calibration", labelKey: "pipeline.stages.calibration.title" },
];

async function refresh() {
  loading.value = true;
  error.value = null;
  try {
    entries.value = await auditApi.list({
      stageId: stageFilter.value || undefined,
      limit: 200,
    });
  } catch (e: unknown) {
    const err = e as {
      response?: { data?: { detail?: string } };
      message?: string;
    };
    error.value = err.response?.data?.detail ?? err.message ?? "failed to load";
  } finally {
    loading.value = false;
  }
}

onMounted(refresh);

const filtered = computed(() => entries.value);

function actionColor(a: AuditEntry["action"]): string {
  switch (a) {
    case "approve":
      return "text-success";
    case "reject":
    case "cancel":
      return "text-danger";
    case "edit":
      return "text-warning";
    case "rerun":
      return "text-accent";
    default:
      return "text-text-muted";
  }
}

function ActionIcon(action: AuditEntry["action"]) {
  return action === "approve"
    ? ShieldCheck
    : action === "rerun"
      ? RefreshCw
      : ShieldAlert;
}
</script>

<template>
  <div class="mx-auto max-w-5xl px-6 pb-24 pt-24">
    <header class="space-y-3 border-b border-line pb-8">
      <div class="flex items-center gap-2 text-2xs text-text-muted">
        <FileClock :size="11" :stroke-width="1.6" />
        <span>{{ t("auditView.system") }}</span>
      </div>
      <h1
        class="font-display font-light text-text-primary"
        style="
          font-size: clamp(1.8rem, 3.5vw, 2.5rem);
          letter-spacing: -0.025em;
        "
      >
        {{ t("auditView.title") }}
      </h1>
      <p
        class="max-w-md text-sm font-light leading-relaxed text-text-secondary"
      >
        {{ t("auditView.subtitle") }}
      </p>
    </header>

    <!-- ── Toolbar ──────────────────────────────────────────────── -->
    <section class="flex flex-wrap items-center gap-3 py-6">
      <div class="flex items-center gap-2 text-2xs text-text-muted">
        <Filter :size="11" :stroke-width="1.6" />
        <span>{{ t("auditView.stage") }}</span>
      </div>
      <select
        v-model="stageFilter"
        class="rounded-md border border-line bg-graphite-deeper/40 px-3 py-1.5 font-mono text-2xs text-text-primary focus:border-accent focus:outline-none"
        @change="refresh"
      >
        <option value="">{{ t("auditView.allStages") }}</option>
        <option v-for="s in STAGES" :key="s.id" :value="s.id">
          {{ t(s.labelKey) }}
        </option>
      </select>

      <button
        class="ml-auto inline-flex items-center gap-2 rounded-full border border-line bg-graphite-surface/40 px-3 py-1.5 text-2xs text-text-secondary transition-colors hover:border-text-muted hover:text-text-primary disabled:cursor-not-allowed disabled:opacity-30"
        :disabled="loading"
        @click="refresh"
      >
        <Loader2
          v-if="loading"
          :size="11"
          :stroke-width="1.6"
          class="animate-spin"
        />
        <RotateCw v-else :size="11" :stroke-width="1.6" />
        <span>{{ t("auditView.refresh") }}</span>
      </button>
    </section>

    <!-- ── States ───────────────────────────────────────────────── -->
    <section
      v-if="error"
      class="rounded-md border border-danger/30 bg-danger/[0.06] p-4 text-2xs text-danger"
    >
      {{ error }}
    </section>

    <section
      v-else-if="!loading && filtered.length === 0"
      class="rounded-md border border-line bg-graphite-surface/40 p-8 text-center text-2xs text-text-muted"
    >
      {{ t("auditView.empty") }}
    </section>

    <!-- ── Entries ──────────────────────────────────────────────── -->
    <ul
      v-else
      class="divide-y divide-line/40 overflow-hidden rounded-lg border border-line bg-graphite-surface/30"
    >
      <li
        v-for="e in filtered"
        :key="e.id"
        class="grid grid-cols-12 items-baseline gap-3 px-4 py-3"
      >
        <span
          class="col-span-3 font-mono text-3xs tabular-nums text-text-muted"
        >
          {{ new Date(e.ts).toLocaleString() }}
        </span>
        <span class="col-span-2 text-2xs text-text-secondary">
          {{ e.stageId }} · {{ e.pageNumber }}
        </span>
        <span
          class="col-span-2 inline-flex items-center gap-1 text-2xs"
          :class="actionColor(e.action)"
        >
          <component
            :is="ActionIcon(e.action)"
            :size="11"
            :stroke-width="1.8"
          />
          {{ e.action }}
        </span>
        <span
          class="col-span-3 truncate font-display text-2xs text-text-primary"
        >
          {{ e.summary }}
        </span>
        <span class="col-span-2 text-right font-mono text-3xs text-text-muted">
          {{ e.actor }}
        </span>
      </li>
    </ul>
  </div>
</template>
