<script setup lang="ts">
import { computed } from "vue";

import type { ReferenceTrajectory } from "@/api/referenceTrajectory";
import {
  extractMissionGuidanceReferenceValues,
  type MissionGuidanceReferenceValues,
} from "@/composers/missionGuidanceReference";
import { t } from "@/i18n/useI18n";

const props = defineProps<{
  reference: ReferenceTrajectory;
  activeInGnc: boolean;
}>();

interface ExtractionResult {
  values: MissionGuidanceReferenceValues | null;
  error: string | null;
}

const extracted = computed<ExtractionResult>(() => {
  try {
    return {
      values: extractMissionGuidanceReferenceValues(props.reference),
      error: null,
    };
  } catch (error) {
    return {
      values: null,
      error: error instanceof Error ? error.message : String(error),
    };
  }
});

const values = computed(() => extracted.value.values);
const generationHash = computed(
  () => props.reference.generation?.generation_artifact_sha256 ?? null,
);

interface Domain {
  min: number;
  max: number;
}

function domainFor(input: readonly number[]): Domain {
  const min = Math.min(...input);
  const max = Math.max(...input);
  if (min !== max) return { min, max };
  const padding = Math.max(1, Math.abs(min) * 0.05);
  return { min: min - padding, max: max + padding };
}

function polylinePoints<T extends { timeS: number }>(
  rows: readonly T[],
  valueOf: (row: T) => number,
  domain: Domain,
): string {
  if (rows.length < 2) return "";
  const width = 640;
  const height = 180;
  const padX = 28;
  const padY = 18;
  const firstTime = rows[0]!.timeS;
  const lastTime = rows[rows.length - 1]!.timeS;
  const timeSpan = Math.max(lastTime - firstTime, Number.EPSILON);
  const valueSpan = Math.max(domain.max - domain.min, Number.EPSILON);
  return rows
    .map((row) => {
      const x =
        padX + ((row.timeS - firstTime) / timeSpan) * (width - 2 * padX);
      const y =
        height -
        padY -
        ((valueOf(row) - domain.min) / valueSpan) * (height - 2 * padY);
      return `${x.toFixed(2)},${y.toFixed(2)}`;
    })
    .join(" ");
}

const attitudeDomain = computed<Domain>(() => {
  const rows = values.value?.attitudeRows ?? [];
  return domainFor(rows.flatMap((row) => [row.pitchDeg, row.bearingDeg ?? 0]));
});
const pitchPoints = computed(() =>
  polylinePoints(
    values.value?.attitudeRows ?? [],
    (row) => row.pitchDeg,
    attitudeDomain.value,
  ),
);
const bearingPoints = computed(() =>
  polylinePoints(
    values.value?.attitudeRows ?? [],
    (row) => row.bearingDeg ?? 0,
    attitudeDomain.value,
  ),
);

const lateralPositionDomain = computed<Domain>(() =>
  domainFor((values.value?.lateralRows ?? []).map((row) => row.positionM)),
);
const lateralVelocityDomain = computed<Domain>(() =>
  domainFor((values.value?.lateralRows ?? []).map((row) => row.velocityMps)),
);
const lateralPositionPoints = computed(() =>
  polylinePoints(
    values.value?.lateralRows ?? [],
    (row) => row.positionM,
    lateralPositionDomain.value,
  ),
);
const lateralVelocityPoints = computed(() =>
  polylinePoints(
    values.value?.lateralRows ?? [],
    (row) => row.velocityMps,
    lateralVelocityDomain.value,
  ),
);

function fmt(value: number | null | undefined, digits = 3): string {
  if (value == null || !Number.isFinite(value)) return "—";
  return value.toLocaleString(undefined, {
    maximumFractionDigits: digits,
    minimumFractionDigits: 0,
  });
}

function timeRange(rows: readonly { timeS: number }[]): string {
  if (rows.length === 0) return "—";
  return `${fmt(rows[0]!.timeS)}–${fmt(rows[rows.length - 1]!.timeS)} s`;
}
</script>

<template>
  <section
    class="border-b border-white/[0.07] px-5 py-7 sm:px-7"
    data-testid="mission-guidance-reference-viewer"
    aria-labelledby="mission-guidance-reference-title"
  >
    <header class="flex flex-wrap items-start justify-between gap-4">
      <div class="max-w-3xl">
        <div class="flex flex-wrap items-center gap-2">
          <h4
            id="mission-guidance-reference-title"
            class="text-sm font-medium text-text-primary"
          >
            {{ t("missionReferenceViewer.title") }}
          </h4>
          <span
            class="rounded border px-2 py-0.5 font-mono text-[0.62rem] uppercase tracking-[0.08em]"
            :class="
              activeInGnc
                ? 'border-success/40 bg-success/[0.08] text-success'
                : 'border-accent/35 bg-accent/[0.07] text-accent'
            "
            data-testid="mission-guidance-reference-state"
          >
            {{
              activeInGnc
                ? t("missionReferenceViewer.active")
                : t("missionReferenceViewer.candidate")
            }}
          </span>
        </div>
        <p class="mt-1 text-xs leading-5 text-text-muted">
          {{ t("missionReferenceViewer.help") }}
        </p>
        <p
          class="mt-2 text-[0.68rem] leading-5 text-text-muted"
          data-rule88-source="mission-generated-guidance-reference"
          data-source="reference-trajectory.generated-package"
        >
          {{ t("missionReferenceViewer.source") }}
        </p>
      </div>
      <div
        v-if="generationHash"
        class="rounded border border-white/[0.08] bg-black/20 px-3 py-2 text-right"
      >
        <div class="text-[0.62rem] uppercase tracking-[0.08em] text-text-muted">
          {{ t("missionReferenceViewer.identity") }}
        </div>
        <div
          class="mt-1 font-mono text-[0.68rem] text-text-secondary"
          :title="generationHash"
          data-testid="mission-guidance-reference-hash"
        >
          {{ generationHash.slice(0, 12) }}
        </div>
      </div>
    </header>

    <div
      v-if="extracted.error"
      role="alert"
      class="mt-5 border-l-2 border-danger bg-danger/[0.07] px-4 py-3 text-xs leading-5 text-danger"
      data-testid="mission-guidance-reference-error"
    >
      <strong>{{ t("missionReferenceViewer.invalid") }}</strong>
      {{ extracted.error }}
    </div>

    <template v-else-if="values">
      <div
        class="mt-6 grid gap-3 sm:grid-cols-2 xl:grid-cols-4"
        data-testid="mission-guidance-reference-summary"
      >
        <div class="rounded-lg border border-white/[0.07] bg-black/15 p-3">
          <div
            class="text-[0.64rem] uppercase tracking-[0.08em] text-text-muted"
          >
            {{ t("missionReferenceViewer.attitudePoints") }}
          </div>
          <div class="mt-1 font-mono text-sm text-text-primary">
            {{ values.attitudeRows.length }}
          </div>
          <div class="mt-1 text-[0.68rem] text-text-muted">
            {{ timeRange(values.attitudeRows) }}
          </div>
        </div>
        <div class="rounded-lg border border-white/[0.07] bg-black/15 p-3">
          <div
            class="text-[0.64rem] uppercase tracking-[0.08em] text-text-muted"
          >
            {{ t("missionReferenceViewer.lateralPoints") }}
          </div>
          <div class="mt-1 font-mono text-sm text-text-primary">
            {{ values.lateralRows.length }}
          </div>
          <div class="mt-1 text-[0.68rem] text-text-muted">
            {{ timeRange(values.lateralRows) }}
          </div>
        </div>
        <div class="rounded-lg border border-white/[0.07] bg-black/15 p-3">
          <div
            class="text-[0.64rem] uppercase tracking-[0.08em] text-text-muted"
          >
            {{ t("missionReferenceViewer.lateralGain") }}
          </div>
          <div class="mt-1 font-mono text-sm text-text-primary">
            {{ fmt(values.lateralKVz) }}
          </div>
          <div class="mt-1 text-[0.68rem] text-text-muted">
            {{ t("missionReferenceViewer.velocityErrorWeight") }}
          </div>
        </div>
        <div class="rounded-lg border border-white/[0.07] bg-black/15 p-3">
          <div
            class="text-[0.64rem] uppercase tracking-[0.08em] text-text-muted"
          >
            {{ t("missionReferenceViewer.firingGeometry") }}
          </div>
          <div class="mt-1 font-mono text-sm text-text-primary">
            {{ fmt(values.lateralFiringAzimuthDeg) }}°
          </div>
          <div class="mt-1 text-[0.68rem] text-text-muted">
            {{
              values.lateralCrossTrackSign > 0
                ? t("missionReferenceViewer.crossTrackPositive")
                : t("missionReferenceViewer.crossTrackNegative")
            }}
          </div>
        </div>
      </div>

      <div
        v-if="
          values.preTablePitchHoldDeg !== null ||
            values.burnoutReferenceSpeedMps !== null
        "
        class="mt-3 flex flex-wrap gap-x-6 gap-y-2 rounded-lg border border-white/[0.07] bg-white/[0.02] px-4 py-3 text-xs"
        data-testid="mission-guidance-reference-datums"
      >
        <span v-if="values.preTablePitchHoldDeg !== null">
          <span class="text-text-muted">{{
            t("missionReferenceViewer.preTablePitch")
          }}</span>
          <strong class="ml-2 font-mono font-normal text-text-primary">{{ fmt(values.preTablePitchHoldDeg) }}°</strong>
        </span>
        <span v-if="values.preTableBearingHoldDeg !== null">
          <span class="text-text-muted">{{
            t("missionReferenceViewer.preTableBearing")
          }}</span>
          <strong class="ml-2 font-mono font-normal text-text-primary">{{ fmt(values.preTableBearingHoldDeg) }}°</strong>
        </span>
        <span v-if="values.burnoutReferenceSpeedMps !== null">
          <span class="text-text-muted">{{
            t("missionReferenceViewer.burnoutSpeed")
          }}</span>
          <strong class="ml-2 font-mono font-normal text-text-primary">{{ fmt(values.burnoutReferenceSpeedMps) }} m/s</strong>
        </span>
      </div>

      <div class="mt-6 grid gap-5 xl:grid-cols-2">
        <figure
          class="overflow-hidden rounded-xl border border-white/[0.08] bg-black/20"
          data-testid="mission-attitude-reference-chart"
        >
          <figcaption
            class="flex flex-wrap items-start justify-between gap-3 border-b border-white/[0.07] px-4 py-3"
          >
            <div>
              <div class="text-xs font-medium text-text-primary">
                {{ t("missionReferenceViewer.attitudeTitle") }}
              </div>
              <div class="mt-1 text-[0.68rem] text-text-muted">
                {{ t("missionReferenceViewer.attitudeAxes") }}
              </div>
            </div>
            <div class="flex gap-3 text-[0.66rem] text-text-secondary">
              <span class="inline-flex items-center gap-1.5">
                <span
                  class="h-0.5 w-5 bg-accent"
                  aria-hidden="true"
                />
                {{ t("missionReferenceViewer.pitch") }}
              </span>
              <span class="inline-flex items-center gap-1.5">
                <span
                  class="h-0.5 w-5 bg-warning"
                  aria-hidden="true"
                />
                {{ t("missionReferenceViewer.bearing") }}
              </span>
            </div>
          </figcaption>
          <svg
            viewBox="0 0 640 180"
            class="h-52 w-full"
            preserveAspectRatio="none"
            role="img"
            :aria-label="t('missionReferenceViewer.attitudeChartAria')"
          >
            <path
              d="M28 18V162H612"
              fill="none"
              stroke="rgba(255,255,255,0.18)"
              vector-effect="non-scaling-stroke"
            />
            <path
              d="M28 90H612"
              fill="none"
              stroke="rgba(255,255,255,0.06)"
              vector-effect="non-scaling-stroke"
            />
            <polyline
              :points="pitchPoints"
              fill="none"
              stroke="rgb(79,184,214)"
              stroke-width="2"
              vector-effect="non-scaling-stroke"
              data-testid="mission-attitude-pitch-line"
            />
            <polyline
              :points="bearingPoints"
              fill="none"
              stroke="rgb(245,184,70)"
              stroke-width="1.6"
              vector-effect="non-scaling-stroke"
              data-testid="mission-attitude-bearing-line"
            />
          </svg>
          <div
            class="flex justify-between border-t border-white/[0.06] px-4 py-2 font-mono text-[0.62rem] text-text-muted"
          >
            <span>{{ fmt(attitudeDomain.min) }}°</span>
            <span>{{ timeRange(values.attitudeRows) }}</span>
            <span>{{ fmt(attitudeDomain.max) }}°</span>
          </div>
        </figure>

        <figure
          class="overflow-hidden rounded-xl border border-white/[0.08] bg-black/20"
          data-testid="mission-lateral-reference-chart"
        >
          <figcaption class="border-b border-white/[0.07] px-4 py-3">
            <div class="text-xs font-medium text-text-primary">
              {{ t("missionReferenceViewer.lateralTitle") }}
            </div>
            <div class="mt-1 text-[0.68rem] text-text-muted">
              {{ t("missionReferenceViewer.lateralAxes") }}
            </div>
          </figcaption>
          <div class="grid sm:grid-cols-2 xl:grid-cols-1 2xl:grid-cols-2">
            <div
              class="border-b border-white/[0.06] sm:border-b-0 sm:border-r xl:border-b xl:border-r-0 2xl:border-b-0 2xl:border-r"
            >
              <div class="px-4 pt-3 text-[0.66rem] text-accent">
                {{ t("missionReferenceViewer.position") }} · m
              </div>
              <svg
                viewBox="0 0 640 180"
                class="h-36 w-full"
                preserveAspectRatio="none"
                role="img"
                :aria-label="t('missionReferenceViewer.positionChartAria')"
              >
                <path
                  d="M28 18V162H612"
                  fill="none"
                  stroke="rgba(255,255,255,0.18)"
                  vector-effect="non-scaling-stroke"
                />
                <polyline
                  :points="lateralPositionPoints"
                  fill="none"
                  stroke="rgb(79,184,214)"
                  stroke-width="2"
                  vector-effect="non-scaling-stroke"
                  data-testid="mission-lateral-position-line"
                />
              </svg>
              <div
                class="flex justify-between px-4 pb-3 font-mono text-[0.6rem] text-text-muted"
              >
                <span>{{ fmt(lateralPositionDomain.min) }}</span>
                <span>{{ fmt(lateralPositionDomain.max) }}</span>
              </div>
            </div>
            <div>
              <div class="px-4 pt-3 text-[0.66rem] text-warning">
                {{ t("missionReferenceViewer.velocity") }} · m/s
              </div>
              <svg
                viewBox="0 0 640 180"
                class="h-36 w-full"
                preserveAspectRatio="none"
                role="img"
                :aria-label="t('missionReferenceViewer.velocityChartAria')"
              >
                <path
                  d="M28 18V162H612"
                  fill="none"
                  stroke="rgba(255,255,255,0.18)"
                  vector-effect="non-scaling-stroke"
                />
                <polyline
                  :points="lateralVelocityPoints"
                  fill="none"
                  stroke="rgb(245,184,70)"
                  stroke-width="2"
                  vector-effect="non-scaling-stroke"
                  data-testid="mission-lateral-velocity-line"
                />
              </svg>
              <div
                class="flex justify-between px-4 pb-3 font-mono text-[0.6rem] text-text-muted"
              >
                <span>{{ fmt(lateralVelocityDomain.min) }}</span>
                <span>{{ fmt(lateralVelocityDomain.max) }}</span>
              </div>
            </div>
          </div>
          <div
            class="border-t border-white/[0.06] px-4 py-2 text-center font-mono text-[0.62rem] text-text-muted"
          >
            {{ timeRange(values.lateralRows) }}
          </div>
        </figure>
      </div>

      <div class="mt-5 grid gap-4 xl:grid-cols-2">
        <details
          class="overflow-hidden rounded-lg border border-white/[0.07] bg-black/15"
          data-testid="mission-attitude-reference-table"
        >
          <summary
            class="cursor-pointer select-none px-4 py-3 text-xs font-medium text-text-secondary hover:text-text-primary"
          >
            {{ t("missionReferenceViewer.attitudeTable") }} ·
            {{ values.attitudeRows.length }}
          </summary>
          <div class="max-h-80 overflow-auto border-t border-white/[0.07]">
            <table class="w-full min-w-[28rem] text-left text-xs">
              <thead class="sticky top-0 bg-graphite-deeper text-text-muted">
                <tr>
                  <th class="px-3 py-2 font-medium">
                    #
                  </th>
                  <th class="px-3 py-2 font-medium">
                    t · s
                  </th>
                  <th class="px-3 py-2 font-medium">
                    {{ t("missionReferenceViewer.pitch") }} · deg
                  </th>
                  <th class="px-3 py-2 font-medium">
                    {{ t("missionReferenceViewer.bearing") }} · deg
                  </th>
                </tr>
              </thead>
              <tbody class="divide-y divide-white/[0.05] font-mono">
                <tr
                  v-for="(row, index) in values.attitudeRows"
                  :key="`${row.timeS}-${index}`"
                  data-mission-attitude-row
                >
                  <td class="px-3 py-2 text-text-muted">
                    {{ index + 1 }}
                  </td>
                  <td class="px-3 py-2 text-text-primary">
                    {{ fmt(row.timeS, 6) }}
                  </td>
                  <td class="px-3 py-2 text-text-primary">
                    {{ fmt(row.pitchDeg, 6) }}
                  </td>
                  <td class="px-3 py-2 text-text-primary">
                    {{ fmt(row.bearingDeg, 6) }}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </details>

        <details
          class="overflow-hidden rounded-lg border border-white/[0.07] bg-black/15"
          data-testid="mission-lateral-reference-table"
        >
          <summary
            class="cursor-pointer select-none px-4 py-3 text-xs font-medium text-text-secondary hover:text-text-primary"
          >
            {{ t("missionReferenceViewer.lateralTable") }} ·
            {{ values.lateralRows.length }}
          </summary>
          <div class="max-h-80 overflow-auto border-t border-white/[0.07]">
            <table class="w-full min-w-[30rem] text-left text-xs">
              <thead class="sticky top-0 bg-graphite-deeper text-text-muted">
                <tr>
                  <th class="px-3 py-2 font-medium">
                    #
                  </th>
                  <th class="px-3 py-2 font-medium">
                    t · s
                  </th>
                  <th class="px-3 py-2 font-medium">
                    {{ t("missionReferenceViewer.position") }} · m
                  </th>
                  <th class="px-3 py-2 font-medium">
                    {{ t("missionReferenceViewer.velocity") }} · m/s
                  </th>
                </tr>
              </thead>
              <tbody class="divide-y divide-white/[0.05] font-mono">
                <tr
                  v-for="(row, index) in values.lateralRows"
                  :key="`${row.timeS}-${index}`"
                  data-mission-lateral-row
                >
                  <td class="px-3 py-2 text-text-muted">
                    {{ index + 1 }}
                  </td>
                  <td class="px-3 py-2 text-text-primary">
                    {{ fmt(row.timeS, 6) }}
                  </td>
                  <td class="px-3 py-2 text-text-primary">
                    {{ fmt(row.positionM, 6) }}
                  </td>
                  <td class="px-3 py-2 text-text-primary">
                    {{ fmt(row.velocityMps, 6) }}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </details>
      </div>
    </template>
  </section>
</template>
