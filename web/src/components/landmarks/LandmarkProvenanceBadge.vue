<script setup lang="ts">
import { ExternalLink, Fingerprint } from "lucide-vue-next";
import { computed } from "vue";
import type {
  LandmarkSourceAssertion,
  LandmarkSourceSummary,
} from "@/types/publicLandmark";
import { t } from "@/i18n/useI18n";

const props = defineProps<{
  assertion: LandmarkSourceAssertion;
  source?: LandmarkSourceSummary | null;
}>();

const tier = computed(() => props.source?.sourceTier ?? 5);
const tone = computed(() =>
  tier.value <= 2 ? "official" : tier.value <= 4 ? "community" : "unknown",
);
const retrieved = computed(() =>
  new Intl.DateTimeFormat(undefined, { dateStyle: "medium" }).format(
    new Date(props.assertion.retrievedAt),
  ),
);
</script>

<template>
  <article
    class="relative border-s border-line-strong ps-4 before:absolute before:-start-[3px] before:top-1 before:h-1.5 before:w-1.5 before:rounded-full"
    :class="
      tone === 'official'
        ? 'before:bg-success'
        : tone === 'community'
          ? 'before:bg-warning'
          : 'before:bg-text-muted'
    "
    data-testid="landmark-provenance-stamp"
  >
    <div class="mb-1 flex items-center justify-between gap-2">
      <span class="font-display text-xs font-medium text-text-primary">{{
        source?.name ?? assertion.sourceId
      }}</span>
      <span
        class="font-mono text-[9px] uppercase tracking-widest"
        :class="tone === 'official' ? 'text-success' : 'text-warning'"
      >
        {{ t("landmarks.tier", { tier }) }}
      </span>
    </div>
    <dl class="space-y-1 text-[10px] text-text-muted">
      <div class="flex justify-between gap-3">
        <dt>{{ t("landmarks.license") }}</dt>
        <dd class="text-end text-text-secondary">
          {{ assertion.licenseName }}
        </dd>
      </div>
      <div class="flex justify-between gap-3">
        <dt>{{ t("landmarks.retrieved") }}</dt>
        <dd class="font-mono text-text-secondary">
          {{ retrieved }}
        </dd>
      </div>
      <div class="flex justify-between gap-3">
        <dt>{{ t("landmarks.rawHash") }}</dt>
        <dd
          class="inline-flex items-center gap-1 font-mono text-text-secondary"
        >
          <Fingerprint :size="10" />{{ assertion.rawPayloadHash.slice(0, 12) }}
        </dd>
      </div>
    </dl>
    <a
      :href="assertion.sourceUrl"
      target="_blank"
      rel="noreferrer"
      class="mt-2 inline-flex items-center gap-1 text-[10px] text-accent hover:text-accent-glow focus:outline-none focus:ring-1 focus:ring-accent"
      data-testid="landmark-source-link"
    >
      {{ t("landmarks.openSource") }} <ExternalLink :size="10" />
    </a>
  </article>
</template>
