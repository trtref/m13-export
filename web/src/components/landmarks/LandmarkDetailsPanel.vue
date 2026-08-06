<script setup lang="ts">
import {
  Archive,
  ArrowLeft,
  Edit3,
  MapPin,
  ShieldCheck,
} from "lucide-vue-next";
import { computed } from "vue";
import LandmarkProvenanceBadge from "./LandmarkProvenanceBadge.vue";
import type {
  LandmarkSourceSummary,
  PublicLandmark,
} from "@/types/publicLandmark";
import { t } from "@/i18n/useI18n";

const props = defineProps<{
  landmark: PublicLandmark;
  sources: LandmarkSourceSummary[];
}>();
defineEmits<{ back: []; edit: []; archive: [] }>();

const sourceById = computed(
  () => new Map(props.sources.map((source) => [source.id, source])),
);
const formatDate = (value: string) =>
  new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(new Date(value));
const verified = computed(() =>
  ["official_source", "human_reviewed", "cross_source_matched"].includes(
    props.landmark.verificationState,
  ),
);
</script>

<template>
  <section
    class="flex min-h-0 flex-1 flex-col"
    data-testid="landmark-details"
  >
    <header class="border-b border-line px-4 py-3">
      <button
        class="mb-3 inline-flex items-center gap-1 text-2xs text-text-muted hover:text-text-primary"
        @click="$emit('back')"
      >
        <ArrowLeft
          :size="12"
          class="rtl:rotate-180"
        />
        {{ t("landmarks.backToLedger") }}
      </button>
      <div class="flex items-start justify-between gap-4">
        <div class="min-w-0">
          <p
            class="font-mono text-[9px] uppercase tracking-[0.18em] text-accent"
          >
            {{ landmark.id.slice(0, 12) }} · v{{ landmark.version }}
          </p>
          <h2
            class="mt-1 text-lg font-semibold text-text-primary"
            dir="auto"
          >
            {{ landmark.nameAr }}
          </h2>
          <p
            v-if="landmark.nameEn"
            class="mt-0.5 text-xs text-text-secondary"
            dir="ltr"
          >
            {{ landmark.nameEn }}
          </p>
          <div class="mt-2 flex flex-wrap items-center gap-1.5">
            <span
              class="border border-warning/35 bg-warning/[0.08] px-1.5 py-0.5 font-mono text-[9px] font-semibold uppercase tracking-wider text-warning"
              data-testid="landmark-reference-only"
            >{{ t("landmarks.referenceOnly") }}</span>
            <span
              class="border border-line-strong bg-white/[0.025] px-1.5 py-0.5 text-[9px] text-text-secondary"
              data-testid="landmark-detail-domain"
            >{{ t(`landmarks.domains.${landmark.domain}`) }}</span>
          </div>
        </div>
        <ShieldCheck
          :size="19"
          :class="verified ? 'text-success' : 'text-warning'"
        />
      </div>
    </header>

    <div class="min-h-0 flex-1 overflow-y-auto px-4 py-4">
      <div
        class="mb-5 grid grid-cols-2 gap-x-4 gap-y-3"
        data-testid="landmark-facts"
      >
        <div>
          <p class="fact-label">
            {{ t("landmarks.category") }}
          </p>
          <p class="fact-value">
            {{ t(`landmarks.categories.${landmark.category}`) }}
          </p>
        </div>
        <div>
          <p class="fact-label">
            {{ t("landmarks.domain") }}
          </p>
          <p class="fact-value">
            {{ t(`landmarks.domains.${landmark.domain}`) }}
          </p>
        </div>
        <div>
          <p class="fact-label">
            {{ t("landmarks.publication") }}
          </p>
          <p class="fact-value">
            {{ t(`landmarks.states.${landmark.publicationState}`) }}
          </p>
        </div>
        <div>
          <p class="fact-label">
            {{ t("landmarks.jurisdiction") }}
          </p>
          <p class="fact-value">
            {{ landmark.countryCode }} · {{ landmark.locality || "—" }}
          </p>
        </div>
        <div>
          <p class="fact-label">
            {{ t("landmarks.verification") }}
          </p>
          <p class="fact-value">
            {{ t(`landmarks.states.${landmark.verificationState}`) }}
          </p>
        </div>
        <div class="col-span-2">
          <p class="fact-label">
            {{ t("landmarks.coordinates") }}
          </p>
          <p
            class="fact-value font-mono"
            dir="ltr"
          >
            {{ landmark.centroidLat.toFixed(6) }},
            {{ landmark.centroidLon.toFixed(6) }}
          </p>
        </div>
        <div>
          <p class="fact-label">
            {{ t("landmarks.accuracy") }}
          </p>
          <p class="fact-value font-mono">
            ±{{ landmark.locationAccuracyM.toLocaleString() }} m
          </p>
        </div>
        <div>
          <p class="fact-label">
            {{ t("landmarks.confidence") }}
          </p>
          <p class="fact-value font-mono">
            {{ Math.round(landmark.confidence * 100) }}%
          </p>
        </div>
        <div>
          <p class="fact-label">
            {{ t("landmarks.geometry") }}
          </p>
          <p class="fact-value">
            {{ landmark.geometry.type }}
          </p>
        </div>
        <div>
          <p class="fact-label">
            {{ t("landmarks.status") }}
          </p>
          <p class="fact-value">
            {{ t(`landmarks.states.${landmark.status}`) }}
          </p>
        </div>
      </div>

      <p
        v-if="landmark.description"
        class="mb-5 border-s-2 border-accent/50 ps-3 text-xs leading-relaxed text-text-secondary"
        dir="auto"
      >
        {{ landmark.description }}
      </p>

      <section class="mb-5">
        <div class="mb-3 flex items-center gap-2">
          <MapPin
            :size="13"
            class="text-accent"
          />
          <h3
            class="font-display text-2xs font-semibold uppercase tracking-widest text-text-primary"
          >
            {{ t("landmarks.evidenceRail") }}
          </h3>
          <span class="font-mono text-[9px] text-text-muted">{{
            landmark.sources.length
          }}</span>
        </div>
        <div
          v-if="landmark.sources.length"
          class="space-y-4"
          data-testid="landmark-evidence-rail"
        >
          <LandmarkProvenanceBadge
            v-for="assertion in landmark.sources"
            :key="assertion.id"
            :assertion="assertion"
            :source="sourceById.get(assertion.sourceId)"
          />
        </div>
        <p
          v-else
          class="text-xs text-warning"
        >
          {{ t("landmarks.noEvidence") }}
        </p>
      </section>

      <dl
        class="space-y-2 border-t border-line pt-4 text-[10px] text-text-muted"
      >
        <div class="flex justify-between gap-3">
          <dt>{{ t("landmarks.created") }}</dt>
          <dd class="font-mono text-text-secondary">
            {{ formatDate(landmark.createdAt) }}
          </dd>
        </div>
        <div class="flex justify-between gap-3">
          <dt>{{ t("landmarks.updated") }}</dt>
          <dd class="font-mono text-text-secondary">
            {{ formatDate(landmark.updatedAt) }}
          </dd>
        </div>
        <div class="flex justify-between gap-3">
          <dt>{{ t("landmarks.createdBy") }}</dt>
          <dd class="font-mono text-text-secondary">
            {{ landmark.createdBy }}
          </dd>
        </div>
      </dl>
    </div>

    <footer class="flex gap-2 border-t border-line p-3">
      <button
        class="action-button flex-1"
        data-testid="landmark-edit"
        @click="$emit('edit')"
      >
        <Edit3 :size="13" /> {{ t("common.edit") }}
      </button>
      <button
        class="action-button border-danger/30 text-danger hover:bg-danger/10"
        data-testid="landmark-archive"
        @click="$emit('archive')"
      >
        <Archive :size="13" /> {{ t("landmarks.archive") }}
      </button>
    </footer>
  </section>
</template>

<style scoped>
.fact-label {
  @apply mb-0.5 text-[9px] uppercase tracking-widest text-text-muted;
}
.fact-value {
  @apply text-xs text-text-secondary;
}
.action-button {
  @apply inline-flex items-center justify-center gap-1.5 rounded border border-line bg-white/[0.025] px-3 py-2 text-xs text-text-secondary transition hover:border-line-strong hover:bg-white/[0.05] hover:text-text-primary focus:outline-none focus:ring-1 focus:ring-accent;
}
</style>
