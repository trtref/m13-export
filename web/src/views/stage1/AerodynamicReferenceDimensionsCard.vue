<script setup lang="ts">
import { computed } from "vue";
import { AlertTriangle, ArrowRight, Ruler } from "lucide-vue-next";
import type { AeroStatus } from "@/api/rockets";
import { t } from "@/i18n/useI18n";

type EffectiveSource = "catalog" | "default" | "custom";

const props = withDefaults(
  defineProps<{
    status: AeroStatus | null;
    referenceDiameterOverride?: number | null;
    referenceAreaOverride?: number | null;
    fallbackGeometryDiameter?: number | null;
    editable?: boolean;
    catalogExpected?: boolean;
    loading?: boolean;
    error?: string | null;
    stageIndex?: number;
  }>(),
  {
    referenceDiameterOverride: null,
    referenceAreaOverride: null,
    fallbackGeometryDiameter: null,
    editable: false,
    catalogExpected: false,
    loading: false,
    error: null,
    stageIndex: 0,
  },
);

const emit = defineEmits<{
  (event: "update-reference-diameter", value: number): void;
  (event: "update-reference-area", value: number | null): void;
}>();

function positiveFinite(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value) && value > 0;
}

const waitingForCatalog = computed(
  () => props.catalogExpected && props.status === null && props.error === null,
);

const geometryDiameter = computed<number | null>(() => {
  const catalogValue = props.status?.geometry_diameter_m;
  if (positiveFinite(catalogValue)) return catalogValue;
  return positiveFinite(props.fallbackGeometryDiameter)
    ? props.fallbackGeometryDiameter
    : null;
});

const referenceDiameter = computed<number | null>(() => {
  if (positiveFinite(props.referenceDiameterOverride)) {
    return props.referenceDiameterOverride;
  }
  const catalogValue = props.status?.reference_diameter_m;
  if (positiveFinite(catalogValue)) return catalogValue;
  return geometryDiameter.value;
});

const referenceSource = computed<EffectiveSource>(() => {
  if (positiveFinite(props.referenceDiameterOverride)) return "custom";
  return props.status?.reference_diameter_source ?? "default";
});

const circularGeometryArea = computed<number | null>(() => {
  const diameter = geometryDiameter.value;
  return diameter === null ? null : Math.PI * (diameter / 2) ** 2;
});

const referenceArea = computed<number | null>(() => {
  if (positiveFinite(props.referenceAreaOverride)) {
    return props.referenceAreaOverride;
  }
  const catalogValue = props.status?.reference_area_m2;
  if (positiveFinite(catalogValue)) return catalogValue;
  return circularGeometryArea.value;
});

const referenceAreaSource = computed<EffectiveSource>(() => {
  if (positiveFinite(props.referenceAreaOverride)) return "custom";
  return props.status?.reference_area_source ?? "default";
});

const areasDiffer = computed(() => {
  const circular = circularGeometryArea.value;
  const reference = referenceArea.value;
  return (
    circular !== null &&
    reference !== null &&
    Math.abs(circular - reference) > 1.0e-9
  );
});

const diametersDiffer = computed(() => {
  const geometry = geometryDiameter.value;
  const reference = referenceDiameter.value;
  return (
    geometry !== null &&
    reference !== null &&
    Math.abs(geometry - reference) > 1.0e-9
  );
});

function onReferenceDiameterChange(event: Event): void {
  const value = Number((event.target as HTMLInputElement).value);
  if (!positiveFinite(value)) return;
  emit("update-reference-diameter", value);
}

function onReferenceAreaChange(event: Event): void {
  const value = Number((event.target as HTMLInputElement).value);
  if (!positiveFinite(value) || value > 100) return;
  emit("update-reference-area", value);
}
</script>

<template>
  <section
    class="relative overflow-hidden rounded-lg border border-line bg-graphite-surface/30"
    data-testid="aero-reference-dimensions-card"
    :data-stage-index="stageIndex"
    aria-labelledby="aero-reference-dimensions-title"
  >
    <div
      class="absolute inset-y-0 left-0 w-px bg-accent/80"
      aria-hidden="true"
    />

    <header
      class="flex flex-col gap-3 border-b border-line/80 px-5 py-4 sm:flex-row sm:items-start sm:justify-between"
    >
      <div class="flex min-w-0 items-start gap-3">
        <div
          class="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-accent/30 bg-accent/[0.07] text-accent"
          aria-hidden="true"
        >
          <Ruler
            :size="16"
            :stroke-width="1.7"
          />
        </div>
        <div>
          <h2
            id="aero-reference-dimensions-title"
            class="font-display text-sm font-semibold tracking-wide text-text-primary"
          >
            {{ t("catalogDataStatus.referenceDimensionsTitle") }}
          </h2>
          <p class="mt-1 max-w-3xl text-xs leading-relaxed text-text-secondary">
            {{ t("catalogDataStatus.referenceDimensionsDescription") }}
          </p>
        </div>
      </div>

      <div
        class="shrink-0 rounded border border-line bg-black/20 px-2.5 py-1.5 font-mono text-3xs tracking-wide text-text-muted"
        data-testid="aero-reference-equation-cue"
      >
        M ∝ q·S·D
        <span class="mx-1.5 text-line">·</span>
        q̂ = q·D/(2V)
      </div>
    </header>

    <div
      v-if="waitingForCatalog || (loading && status === null)"
      class="grid gap-0 sm:grid-cols-[1fr_auto_1fr]"
      data-testid="aero-reference-dimensions-loading"
      role="status"
      aria-live="polite"
    >
      <div class="space-y-3 px-5 py-5">
        <div class="h-2.5 w-36 animate-pulse rounded bg-line/70" />
        <div class="h-7 w-24 animate-pulse rounded bg-line/50" />
        <div class="h-2.5 w-52 animate-pulse rounded bg-line/40" />
      </div>
      <div class="hidden w-px bg-line/80 sm:block" />
      <div class="space-y-3 px-5 py-5">
        <div class="h-2.5 w-44 animate-pulse rounded bg-accent/20" />
        <div class="h-7 w-32 animate-pulse rounded bg-accent/15" />
        <div class="h-2.5 w-56 animate-pulse rounded bg-line/40" />
      </div>
      <span class="sr-only">{{ t("catalogDataStatus.loading") }}</span>
    </div>

    <div
      v-else
      class="grid gap-0 sm:grid-cols-[1fr_auto_1fr]"
      data-testid="aero-reference-dimensions-values"
    >
      <div class="px-5 py-5">
        <div
          class="text-3xs font-medium uppercase tracking-[0.16em] text-text-muted"
        >
          {{ t("catalogDataStatus.geometryDiameterLabel") }}
        </div>
        <div class="mt-2 flex items-baseline gap-2">
          <span
            class="font-mono text-2xl font-medium tabular-nums text-text-primary"
            data-testid="aero-geometry-diameter-value"
          >
            {{ geometryDiameter === null ? "—" : geometryDiameter.toFixed(3) }}
          </span>
          <span class="font-mono text-xs text-text-muted">m</span>
        </div>
        <p class="mt-2 text-xs leading-relaxed text-text-muted">
          {{ t("catalogDataStatus.geometryDiameterHint") }}
        </p>
        <div class="mt-3 font-mono text-3xs text-text-muted">
          D<sub>geometry</sub>
        </div>
      </div>

      <div
        class="relative flex h-9 items-center justify-center sm:h-auto sm:w-10"
        data-testid="aero-reference-relation-marker"
        aria-hidden="true"
      >
        <div
          class="absolute inset-x-5 top-1/2 h-px bg-line/80 sm:inset-x-auto sm:inset-y-0 sm:left-1/2 sm:h-auto sm:w-px"
        />
        <span
          class="relative flex h-6 w-6 items-center justify-center rounded-full border border-line bg-graphite-surface text-text-muted"
        >
          <ArrowRight
            class="rotate-90 sm:rotate-0"
            :size="12"
            :stroke-width="1.8"
          />
        </span>
      </div>

      <div
        class="border-t border-line/80 bg-accent/[0.025] px-5 py-5 sm:border-l-0 sm:border-t-0"
      >
        <div class="flex flex-wrap items-center gap-2">
          <div
            class="text-3xs font-semibold uppercase tracking-[0.16em] text-accent"
          >
            {{ t("catalogDataStatus.referenceDiameterBasis") }}
          </div>
        </div>

        <div
          class="mt-2 flex flex-wrap items-center gap-2"
          data-testid="aero-reference-diameter-value-row"
        >
          <input
            v-if="editable && referenceDiameter !== null"
            class="w-32 rounded-md border border-accent/45 bg-black/30 px-2.5 py-1.5 font-mono text-xl font-medium tabular-nums text-text-primary outline-none transition-colors hover:border-accent/70 focus:border-accent focus:ring-1 focus:ring-accent/30"
            type="number"
            min="0.000001"
            max="10"
            step="0.001"
            :value="referenceDiameter"
            :aria-label="t('catalogDataStatus.referenceDiameterInput')"
            data-testid="aero-reference-diameter-input"
            @change="onReferenceDiameterChange"
          >
          <span
            v-else
            class="font-mono text-2xl font-medium tabular-nums text-accent"
            data-testid="aero-reference-diameter-value"
          >
            {{
              referenceDiameter === null ? "—" : referenceDiameter.toFixed(3)
            }}
          </span>
          <span class="font-mono text-xs text-text-muted">m</span>
          <span
            class="rounded border border-accent/30 bg-accent/[0.07] px-1.5 py-0.5 font-mono text-3xs uppercase tracking-wider text-accent"
            data-testid="aero-reference-diameter-source"
          >
            {{ t(`catalogDataStatus.source.${referenceSource}`) }}
          </span>
        </div>
        <p class="mt-2 text-xs leading-relaxed text-text-muted">
          {{ t("catalogDataStatus.referenceDiameterHint") }}
        </p>
        <div class="mt-3 font-mono text-3xs text-accent/80">
          D<sub>body</sub>
        </div>
      </div>
    </div>

    <div
      v-if="!waitingForCatalog && !(loading && status === null)"
      class="grid border-t border-line/80 sm:grid-cols-2"
      data-testid="aero-reference-area-row"
    >
      <div class="px-5 py-4">
        <div
          class="text-3xs font-medium uppercase tracking-[0.16em] text-text-muted"
        >
          {{ t("catalogDataStatus.circularGeometryAreaLabel") }}
        </div>
        <div class="mt-2 flex items-baseline gap-2">
          <span
            class="font-mono text-lg tabular-nums text-text-secondary"
            data-testid="aero-circular-area-value"
          >
            {{
              circularGeometryArea === null
                ? "—"
                : circularGeometryArea.toFixed(6)
            }}
          </span>
          <span class="font-mono text-xs text-text-muted">m²</span>
        </div>
        <p class="mt-1 text-xs text-text-muted">
          π·D²/4
        </p>
      </div>

      <div
        class="border-t border-line/80 bg-accent/[0.025] px-5 py-4 sm:border-l sm:border-t-0"
      >
        <div
          class="text-3xs font-semibold uppercase tracking-[0.16em] text-accent"
        >
          {{ t("catalogDataStatus.referenceAreaBasis") }}
        </div>
        <div class="mt-2 flex flex-wrap items-center gap-2">
          <input
            v-if="editable && referenceArea !== null"
            class="w-40 rounded-md border border-accent/45 bg-black/30 px-2.5 py-1.5 font-mono text-lg tabular-nums text-text-primary outline-none transition-colors hover:border-accent/70 focus:border-accent focus:ring-1 focus:ring-accent/30"
            type="number"
            min="0.000001"
            max="100"
            step="0.000001"
            :value="referenceArea"
            :aria-label="t('catalogDataStatus.referenceAreaInput')"
            data-testid="aero-reference-area-input"
            @change="onReferenceAreaChange"
          >
          <span
            v-else
            class="font-mono text-lg tabular-nums text-accent"
            data-testid="aero-reference-area-value"
          >
            {{ referenceArea === null ? "—" : referenceArea.toFixed(6) }}
          </span>
          <span class="font-mono text-xs text-text-muted">m²</span>
          <span
            class="rounded border border-accent/30 bg-accent/[0.07] px-1.5 py-0.5 font-mono text-3xs uppercase tracking-wider text-accent"
            data-testid="aero-reference-area-source"
          >
            {{ t(`catalogDataStatus.source.${referenceAreaSource}`) }}
          </span>
          <button
            v-if="editable && positiveFinite(referenceAreaOverride)"
            type="button"
            class="rounded border border-line px-2 py-1 text-3xs text-text-muted transition-colors hover:border-accent/50 hover:text-accent"
            data-testid="aero-reference-area-reset"
            @click="emit('update-reference-area', null)"
          >
            {{ t("catalogDataStatus.referenceAreaReset") }}
          </button>
        </div>
        <p class="mt-1 text-xs text-text-muted">
          {{ t("catalogDataStatus.referenceAreaHint") }}
        </p>
      </div>
    </div>

    <div
      v-if="error"
      class="flex items-start gap-2 border-t border-red-500/25 bg-red-500/[0.05] px-5 py-3 text-xs text-red-300"
      data-testid="aero-reference-dimensions-error"
      role="alert"
    >
      <AlertTriangle
        :size="14"
        :stroke-width="1.8"
        class="mt-0.5 shrink-0"
      />
      <span>{{ t("catalogDataStatus.loadFailed", { error }) }}</span>
    </div>

    <div
      v-else-if="diametersDiffer || areasDiffer"
      class="flex items-start gap-2 border-t border-amber-500/25 bg-amber-500/[0.045] px-5 py-3 text-xs text-amber-300"
      data-testid="aero-reference-dimensions-distinct"
      role="note"
    >
      <AlertTriangle
        :size="14"
        :stroke-width="1.8"
        class="mt-0.5 shrink-0"
      />
      <span>
        {{ t("catalogDataStatus.referenceDimensionsDistinct") }}:
        <span class="font-mono">
          D_geometry = {{ geometryDiameter?.toFixed(3) }} m · D_body =
          {{ referenceDiameter?.toFixed(3) }} m · S_ref =
          {{ referenceArea?.toFixed(6) }} m²
        </span>
      </span>
    </div>
  </section>
</template>
