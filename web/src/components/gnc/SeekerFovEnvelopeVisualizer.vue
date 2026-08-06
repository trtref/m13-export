<script setup lang="ts">
import { computed, ref } from "vue";
import { Aperture, Crosshair, RadioTower } from "lucide-vue-next";

import type { SeekerOverrideRequest, SeekerReport } from "@/api/sim";
import { t } from "@/i18n/useI18n";
import {
  buildSeekerEnvelopePreview,
  sampleSeekerSnrProfile,
  type SeekerEnvelopeLimitingGate,
  type SeekerEnvelopeValueSource,
} from "@/lib/seekerEnvelopePreview";

const props = withDefaults(
  defineProps<{
    enabled?: boolean;
    config?: SeekerOverrideRequest | null;
    readOnly?: boolean;
    runReport?: SeekerReport | null;
  }>(),
  {
    enabled: false,
    config: null,
    readOnly: false,
    runReport: null,
  },
);

type FocusedBoundary = "range" | "snr" | "effective" | null;

const focusedBoundary = ref<FocusedBoundary>(null);
const preview = computed(() => buildSeekerEnvelopePreview(props.config));
const profile = computed(() =>
  preview.value == null ? [] : sampleSeekerSnrProfile(preview.value),
);

const ORIGIN_X = 110;
const ORIGIN_Y = 105;
const OUTER_RADIUS = 92;

const angularHalfWidthRad = computed<number>(() => {
  const value = preview.value;
  if (value == null) return 0;
  return value.fovHalfAngleRad.value;
});

function polarPoint(radius: number, angleRad: number): [number, number] {
  return [
    ORIGIN_X + radius * Math.cos(angleRad),
    ORIGIN_Y + radius * Math.sin(angleRad),
  ];
}

function sectorPathFor(radius: number, angle: number): string {
  if (angle >= Math.PI - 1e-9) {
    return `M ${ORIGIN_X + radius} ${ORIGIN_Y} A ${radius} ${radius} 0 1 1 ${ORIGIN_X - radius} ${ORIGIN_Y} A ${radius} ${radius} 0 1 1 ${ORIGIN_X + radius} ${ORIGIN_Y} Z`;
  }
  const upper = polarPoint(radius, -angle);
  const lower = polarPoint(radius, angle);
  const largeArc = angle * 2 > Math.PI ? 1 : 0;
  return `M ${ORIGIN_X} ${ORIGIN_Y} L ${upper[0]} ${upper[1]} A ${radius} ${radius} 0 ${largeArc} 1 ${lower[0]} ${lower[1]} Z`;
}

function sectorPath(radius: number): string {
  return sectorPathFor(radius, angularHalfWidthRad.value);
}

function rangeArcPath(radius: number): string {
  const angle = angularHalfWidthRad.value;
  if (angle >= Math.PI - 1e-9) {
    return `M ${ORIGIN_X + radius} ${ORIGIN_Y} A ${radius} ${radius} 0 1 1 ${ORIGIN_X - radius} ${ORIGIN_Y} A ${radius} ${radius} 0 1 1 ${ORIGIN_X + radius} ${ORIGIN_Y}`;
  }
  const upper = polarPoint(radius, -angle);
  const lower = polarPoint(radius, angle);
  const largeArc = angle * 2 > Math.PI ? 1 : 0;
  return `M ${upper[0]} ${upper[1]} A ${radius} ${radius} 0 ${largeArc} 1 ${lower[0]} ${lower[1]}`;
}

const rangeDomainMaximumM = computed<number>(() => {
  const value = preview.value;
  if (value == null) return 1;
  return Math.max(value.maximumRangeM.value, value.snrThresholdRangeM);
});

function projectedRadius(rangeM: number): number {
  return OUTER_RADIUS * (rangeM / rangeDomainMaximumM.value);
}

const maximumRangeRadius = computed(() =>
  preview.value == null
    ? 0
    : projectedRadius(preview.value.maximumRangeM.value),
);
const snrRangeRadius = computed(() =>
  preview.value == null ? 0 : projectedRadius(preview.value.snrThresholdRangeM),
);
const effectiveRangeRadius = computed(() =>
  preview.value == null
    ? 0
    : projectedRadius(preview.value.effectiveAcquisitionRangeM),
);

const profilePath = computed<string>(() => {
  const points = profile.value;
  const value = preview.value;
  if (points.length < 2 || value == null) return "";
  const x0 = 24;
  const x1 = 336;
  const y0 = 12;
  const y1 = 94;
  const ranges = points.map((point) => Math.log10(point.rangeM));
  const snrs = points.map((point) => point.snrDb);
  const minX = Math.min(...ranges);
  const maxX = Math.max(...ranges);
  const minY = Math.min(...snrs, value.snrThresholdDb.value) - 2;
  const maxY = Math.max(...snrs, value.nominalSnrDb.value) + 2;
  return points
    .map((point, index) => {
      const x =
        maxX === minX
          ? x0
          : x0 +
            ((Math.log10(point.rangeM) - minX) / (maxX - minX)) * (x1 - x0);
      const y =
        maxY === minY
          ? y1
          : y1 - ((point.snrDb - minY) / (maxY - minY)) * (y1 - y0);
      return `${index === 0 ? "M" : "L"} ${x.toFixed(3)} ${y.toFixed(3)}`;
    })
    .join(" ");
});

const thresholdY = computed<number>(() => {
  const points = profile.value;
  const value = preview.value;
  if (points.length === 0 || value == null) return 94;
  const snrs = points.map((point) => point.snrDb);
  const minY = Math.min(...snrs, value.snrThresholdDb.value) - 2;
  const maxY = Math.max(...snrs, value.nominalSnrDb.value) + 2;
  return 94 - ((value.snrThresholdDb.value - minY) / (maxY - minY)) * 82;
});

const crossingX = computed<number>(() => {
  const points = profile.value;
  const value = preview.value;
  if (points.length === 0 || value == null) return 24;
  const minX = Math.log10(points[0].rangeM);
  const maxX = Math.log10(points[points.length - 1].rangeM);
  if (maxX === minX) return 24;
  return (
    24 + ((Math.log10(value.snrThresholdRangeM) - minX) / (maxX - minX)) * 312
  );
});

function setBoundaryFocus(boundary: Exclude<FocusedBoundary, null>): void {
  focusedBoundary.value = focusedBoundary.value === boundary ? null : boundary;
}

function boundaryClass(boundary: Exclude<FocusedBoundary, null>): string {
  return focusedBoundary.value == null || focusedBoundary.value === boundary
    ? "opacity-100"
    : "opacity-25";
}

function formatRange(rangeM: number): string {
  if (!Number.isFinite(rangeM)) return "—";
  if (Math.abs(rangeM) >= 1_000) return `${(rangeM / 1_000).toFixed(3)} km`;
  return `${rangeM.toFixed(1)} m`;
}

function formatDegrees(angleRad: number): string {
  return `${((angleRad * 180) / Math.PI).toFixed(3)}°`;
}

function sourceLabel(source: SeekerEnvelopeValueSource): string {
  return t(`gncSeekerCard.envelope.source.${source}`);
}

function gateLabel(gate: SeekerEnvelopeLimitingGate): string {
  return t(`gncSeekerCard.envelope.gate.${gate}`);
}

const runBands = computed(() =>
  props.runReport?.per_band_snr_db == null
    ? []
    : Object.entries(props.runReport.per_band_snr_db).filter((entry) =>
        Number.isFinite(entry[1]),
      ),
);
</script>

<template>
  <section
    class="seeker-envelope-container overflow-hidden rounded-lg border border-line bg-graphite-deeper/45"
    data-testid="seeker-envelope-visualizer"
    :data-state="!enabled ? 'off' : preview == null ? 'unavailable' : 'ready'"
  >
    <header
      class="flex flex-wrap items-start justify-between gap-2 border-b border-line/80 px-3 py-2.5"
    >
      <div class="flex min-w-0 items-start gap-2">
        <Aperture
          class="mt-0.5 shrink-0 text-accent"
          :size="14"
          :stroke-width="1.7"
          aria-hidden="true"
        />
        <div class="min-w-0">
          <p
            class="text-3xs font-semibold uppercase tracking-[0.14em] text-accent"
          >
            {{ t("gncSeekerCard.envelope.eyebrow") }}
          </p>
          <h4 class="text-xs font-medium text-text-primary">
            {{ t("gncSeekerCard.envelope.title") }}
          </h4>
        </div>
      </div>
      <span
        class="rounded border px-2 py-0.5 font-mono text-[10px] uppercase tracking-wide"
        :class="
          preview == null
            ? 'border-line text-text-tertiary'
            : 'border-accent/40 bg-accent/10 text-accent'
        "
      >
        {{
          !enabled
            ? t("gncSeekerCard.envelope.off")
            : preview == null
              ? t("gncSeekerCard.envelope.unavailable")
              : gateLabel(preview.limitingGate)
        }}
      </span>
    </header>

    <div
      v-if="!enabled || preview == null"
      class="flex items-start gap-2 px-3 py-3 text-3xs leading-relaxed text-text-muted"
      data-testid="seeker-envelope-empty"
    >
      <Crosshair
        class="mt-0.5 shrink-0"
        :size="13"
        aria-hidden="true"
      />
      <p>
        {{
          !enabled
            ? t("gncSeekerCard.envelope.offHint")
            : config == null
              ? t("gncSeekerCard.envelope.presenceOnlyHint")
              : t("gncSeekerCard.envelope.invalidHint")
        }}
      </p>
    </div>

    <div
      v-else
      class="seeker-envelope-layout grid min-w-0 gap-3 p-3"
    >
      <div class="min-w-0 space-y-2">
        <div
          class="rounded-md border border-line/80 bg-[#070b0e] p-2"
          dir="ltr"
        >
          <svg
            class="h-auto w-full"
            viewBox="0 0 360 210"
            role="img"
            :aria-label="t('gncSeekerCard.envelope.geometryAria')"
            data-testid="seeker-envelope-geometry"
          >
            <defs>
              <linearGradient
                id="seeker-fov-fill"
                x1="0"
                x2="1"
              >
                <stop
                  offset="0"
                  stop-color="#22d3ee"
                  stop-opacity="0.2"
                />
                <stop
                  offset="1"
                  stop-color="#22d3ee"
                  stop-opacity="0.035"
                />
              </linearGradient>
              <filter
                id="seeker-glow"
                x="-50%"
                y="-50%"
                width="200%"
                height="200%"
              >
                <feGaussianBlur
                  stdDeviation="2.2"
                  result="blur"
                />
                <feMerge>
                  <feMergeNode in="blur" />
                  <feMergeNode in="SourceGraphic" />
                </feMerge>
              </filter>
            </defs>
            <path
              :d="sectorPath(OUTER_RADIUS)"
              fill="url(#seeker-fov-fill)"
              stroke="#22d3ee"
              stroke-opacity=".55"
              stroke-width="1"
            />
            <path
              v-if="preview.isGimballed && preview.gimbalAzLimitRad"
              :d="
                sectorPathFor(OUTER_RADIUS + 7, preview.gimbalAzLimitRad.value)
              "
              fill="#a78bfa"
              fill-opacity=".025"
              stroke="#a78bfa"
              stroke-dasharray="3 4"
              stroke-opacity=".75"
              stroke-width="1.2"
              data-boundary="gimbal-sweep"
            />
            <line
              x1="18"
              :y1="ORIGIN_Y"
              x2="218"
              :y2="ORIGIN_Y"
              stroke="#334155"
              stroke-dasharray="3 4"
            />
            <path
              :d="rangeArcPath(maximumRangeRadius)"
              fill="none"
              stroke="#f59e0b"
              :stroke-width="focusedBoundary === 'range' ? 3 : 1.6"
              :class="boundaryClass('range')"
              data-boundary="range"
            />
            <path
              :d="rangeArcPath(snrRangeRadius)"
              fill="none"
              stroke="#a78bfa"
              stroke-dasharray="5 3"
              :stroke-width="focusedBoundary === 'snr' ? 3 : 1.7"
              :class="boundaryClass('snr')"
              data-boundary="snr"
            />
            <path
              :d="rangeArcPath(effectiveRangeRadius)"
              fill="none"
              stroke="#34d399"
              :stroke-width="focusedBoundary === 'effective' ? 4 : 2.3"
              :class="boundaryClass('effective')"
              filter="url(#seeker-glow)"
              data-boundary="effective"
            />
            <circle
              :cx="ORIGIN_X"
              :cy="ORIGIN_Y"
              r="4"
              fill="#e2e8f0"
            />
            <circle
              :cx="ORIGIN_X"
              :cy="ORIGIN_Y"
              r="9"
              fill="none"
              stroke="#64748b"
            />
            <text
              x="232"
              y="38"
              fill="#94a3b8"
              font-size="10"
            >
              {{ t("gncSeekerCard.envelope.fovCone") }}
            </text>
            <text
              x="232"
              y="56"
              fill="#e2e8f0"
              font-family="monospace"
              font-size="12"
            >
              ±{{ formatDegrees(angularHalfWidthRad) }}
            </text>
            <text
              x="232"
              y="82"
              fill="#94a3b8"
              font-size="10"
            >
              {{ t("gncSeekerCard.envelope.effective") }}
            </text>
            <text
              x="232"
              y="100"
              fill="#34d399"
              font-family="monospace"
              font-size="12"
            >
              {{ formatRange(preview.effectiveAcquisitionRangeM) }}
            </text>
            <text
              x="232"
              y="132"
              fill="#64748b"
              font-size="9"
            >
              {{ t("gncSeekerCard.envelope.notToScale") }}
            </text>
          </svg>
        </div>

        <div
          class="rounded-md border border-line/80 bg-[#070b0e] p-2"
          dir="ltr"
        >
          <div class="mb-1 flex items-center justify-between gap-2 px-1">
            <span
              class="text-[10px] uppercase tracking-wide text-text-tertiary"
            >{{ t("gncSeekerCard.envelope.profileTitle") }}</span>
            <span class="font-mono text-[10px] text-text-muted">SNR(R)</span>
          </div>
          <svg
            class="h-auto w-full"
            viewBox="0 0 360 112"
            role="img"
            :aria-label="t('gncSeekerCard.envelope.profileAria')"
            data-testid="seeker-snr-profile"
          >
            <line
              x1="24"
              y1="94"
              x2="336"
              y2="94"
              stroke="#334155"
            />
            <line
              x1="24"
              y1="12"
              x2="24"
              y2="94"
              stroke="#334155"
            />
            <line
              x1="24"
              :y1="thresholdY"
              x2="336"
              :y2="thresholdY"
              stroke="#f59e0b"
              stroke-dasharray="4 3"
            />
            <path
              :d="profilePath"
              fill="none"
              stroke="#22d3ee"
              stroke-width="2"
            />
            <circle
              :cx="crossingX"
              :cy="thresholdY"
              r="4"
              fill="#a78bfa"
              stroke="#f8fafc"
              stroke-width="1"
            />
            <text
              x="28"
              :y="Math.max(10, thresholdY - 4)"
              fill="#f59e0b"
              font-size="9"
            >
              {{ preview.snrThresholdDb.value.toFixed(2) }} dB
            </text>
            <text
              x="24"
              y="107"
              fill="#64748b"
              font-size="9"
            >
              {{ formatRange(profile[0]?.rangeM ?? 0) }}
            </text>
            <text
              x="336"
              y="107"
              text-anchor="end"
              fill="#64748b"
              font-size="9"
            >
              {{ formatRange(profile[profile.length - 1]?.rangeM ?? 0) }}
            </text>
          </svg>
        </div>
      </div>

      <div class="min-w-0 space-y-2">
        <div
          class="grid gap-1.5"
          role="group"
          :aria-label="t('gncSeekerCard.envelope.legendAria')"
        >
          <button
            type="button"
            class="grid min-w-0 grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-2 rounded-md border border-line/80 bg-graphite-panel/70 px-2.5 py-2 text-start transition-colors enabled:hover:border-warning/60 disabled:cursor-default"
            :aria-pressed="focusedBoundary === 'range'"
            data-testid="seeker-focus-range"
            @click="setBoundaryFocus('range')"
          >
            <span class="h-2 w-2 rounded-full bg-warning" />
            <span class="truncate text-3xs text-text-muted">{{
              t("gncSeekerCard.envelope.hardMaximum")
            }}</span>
            <span class="font-mono text-3xs tabular-nums text-text-primary">{{
              formatRange(preview.maximumRangeM.value)
            }}</span>
          </button>
          <button
            type="button"
            class="grid min-w-0 grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-2 rounded-md border border-line/80 bg-graphite-panel/70 px-2.5 py-2 text-start transition-colors enabled:hover:border-violet-400/60 disabled:cursor-default"
            :aria-pressed="focusedBoundary === 'snr'"
            data-testid="seeker-focus-snr"
            @click="setBoundaryFocus('snr')"
          >
            <span class="h-2 w-2 rounded-full bg-violet-400" />
            <span class="truncate text-3xs text-text-muted">{{
              t("gncSeekerCard.envelope.snrBoundary")
            }}</span>
            <span class="font-mono text-3xs tabular-nums text-text-primary">{{
              formatRange(preview.snrThresholdRangeM)
            }}</span>
          </button>
          <button
            type="button"
            class="grid min-w-0 grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-2 rounded-md border border-line/80 bg-graphite-panel/70 px-2.5 py-2 text-start transition-colors enabled:hover:border-success/60 disabled:cursor-default"
            :aria-pressed="focusedBoundary === 'effective'"
            data-testid="seeker-focus-effective"
            @click="setBoundaryFocus('effective')"
          >
            <span class="h-2 w-2 rounded-full bg-success" />
            <span class="truncate text-3xs text-text-muted">{{
              t("gncSeekerCard.envelope.effective")
            }}</span>
            <span class="font-mono text-3xs tabular-nums text-success">{{
              formatRange(preview.effectiveAcquisitionRangeM)
            }}</span>
          </button>
        </div>

        <dl
          class="grid gap-x-2 gap-y-1 rounded-md border border-line/80 bg-graphite-panel/40 p-2.5 text-3xs sm:grid-cols-[minmax(0,1fr)_auto]"
        >
          <dt class="text-text-muted">
            {{ t("gncSeekerCard.envelope.referenceRange") }}
          </dt>
          <dd class="text-end font-mono text-text-primary">
            {{ formatRange(preview.referenceRangeM.value) }}
            <span class="text-[9px] text-text-tertiary">· {{ sourceLabel(preview.referenceRangeM.source) }}</span>
          </dd>
          <dt class="text-text-muted">
            {{ t("gncSeekerCard.envelope.nominalSnr") }}
          </dt>
          <dd class="text-end font-mono text-text-primary">
            {{ preview.nominalSnrDb.value.toFixed(2) }} dB
            <span class="text-[9px] text-text-tertiary">· {{ sourceLabel(preview.nominalSnrDb.source) }}</span>
          </dd>
          <dt class="text-text-muted">
            {{ t("gncSeekerCard.envelope.exponent") }}
          </dt>
          <dd class="text-end font-mono text-text-primary">
            n={{ preview.rangeSnrExponent.value.toFixed(3) }}
            <span class="text-[9px] text-text-tertiary">· {{ sourceLabel(preview.rangeSnrExponent.source) }}</span>
          </dd>
          <template
            v-if="
              preview.isGimballed &&
                preview.gimbalAzLimitRad &&
                preview.gimbalElLimitRad
            "
          >
            <dt class="text-text-muted">
              {{ t("gncSeekerCard.envelope.gimbalTravel") }}
            </dt>
            <dd class="text-end font-mono text-text-primary">
              AZ ±{{ formatDegrees(preview.gimbalAzLimitRad.value) }} · EL ±{{
                formatDegrees(preview.gimbalElLimitRad.value)
              }}
            </dd>
          </template>
        </dl>

        <p
          v-if="preview.isGimballed"
          class="rounded-md border border-warning/30 bg-warning/5 px-2.5 py-2 text-3xs leading-relaxed text-warning"
        >
          {{ t("gncSeekerCard.envelope.gimbalDisclosure") }}
        </p>
        <p
          class="text-3xs leading-relaxed text-text-tertiary"
          data-testid="seeker-clean-path-disclosure"
        >
          {{ t("gncSeekerCard.envelope.cleanPathDisclosure") }}
        </p>
      </div>
    </div>

    <div
      v-if="runReport"
      class="border-t border-line bg-graphite-panel/25 px-3 py-3"
      data-testid="seeker-run-evidence"
    >
      <div class="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div class="flex items-center gap-2">
          <RadioTower
            :size="13"
            class="text-success"
            aria-hidden="true"
          />
          <p
            class="text-3xs font-semibold uppercase tracking-wide text-text-secondary"
          >
            {{ t("gncSeekerCard.envelope.runEvidence") }}
          </p>
        </div>
        <span
          class="rounded border border-success/35 bg-success/10 px-2 py-0.5 font-mono text-[9px] uppercase text-success"
        >{{ t("gncSeekerCard.envelope.latestRunSource") }}</span>
      </div>
      <dl class="seeker-evidence-grid grid gap-2 text-3xs">
        <div>
          <dt class="text-text-tertiary">
            {{ t("gncSeekerCard.envelope.lockTicks") }}
          </dt>
          <dd class="font-mono text-text-primary">
            {{ runReport.locked_ticks }} / {{ runReport.measurements_total }}
          </dd>
        </div>
        <div>
          <dt class="text-text-tertiary">
            {{ t("gncSeekerCard.envelope.lockDuration") }}
          </dt>
          <dd class="font-mono text-text-primary">
            {{ runReport.lock_duration_s.toFixed(6) }} s
          </dd>
        </div>
        <div>
          <dt class="text-text-tertiary">
            {{ t("gncSeekerCard.envelope.lockRange") }}
          </dt>
          <dd class="font-mono text-text-primary">
            {{
              runReport.locked_ticks === 0
                ? t("gncSeekerCard.envelope.neverLocked")
                : `${formatRange(runReport.min_range_during_lock_m)} — ${formatRange(runReport.max_range_during_lock_m)}`
            }}
          </dd>
        </div>
        <div>
          <dt class="text-text-tertiary">
            {{ t("gncSeekerCard.envelope.peakFinalSnr") }}
          </dt>
          <dd class="font-mono text-text-primary">
            {{ runReport.peak_snr_db.toFixed(3) }} /
            {{ runReport.final_snr_db.toFixed(3) }} dB
          </dd>
        </div>
        <div>
          <dt class="text-text-tertiary">
            {{ t("gncSeekerCard.envelope.lockTimes") }}
          </dt>
          <dd class="font-mono text-text-primary">
            {{
              runReport.lock_acquired_time_s == null
                ? "—"
                : `${runReport.lock_acquired_time_s.toFixed(6)} s`
            }}
            /
            {{
              runReport.lock_lost_time_s == null
                ? "—"
                : `${runReport.lock_lost_time_s.toFixed(6)} s`
            }}
          </dd>
        </div>
        <div>
          <dt class="text-text-tertiary">
            {{ t("gncSeekerCard.envelope.lostLock") }}
          </dt>
          <dd class="font-mono text-text-primary">
            {{ runReport.lost_of_lock_count }}
          </dd>
        </div>
        <div>
          <dt class="text-text-tertiary">
            {{ t("gncSeekerCard.envelope.failReason") }}
          </dt>
          <dd class="font-mono text-text-primary">
            {{ runReport.primary_fail_reason }}
          </dd>
        </div>
        <div>
          <dt class="text-text-tertiary">
            {{ t("gncSeekerCard.envelope.finalLosRate") }}
          </dt>
          <dd class="font-mono text-text-primary">
            {{ runReport.final_los_rate_dps_norm.toFixed(6) }} °/s
          </dd>
        </div>
        <div v-if="runReport.atmospheric_attenuation_db != null">
          <dt class="text-text-tertiary">
            {{ t("gncSeekerCard.envelope.atmosphericLoss") }}
          </dt>
          <dd class="font-mono text-text-primary">
            {{ runReport.atmospheric_attenuation_db.toFixed(6) }} dB
          </dd>
        </div>
        <div
          v-for="[band, snr] in runBands"
          :key="band"
        >
          <dt class="text-text-tertiary">
            {{ band }} SNR
          </dt>
          <dd class="font-mono text-text-primary">
            {{ snr.toFixed(6) }} dB
          </dd>
        </div>
      </dl>
      <p class="mt-2 text-[10px] leading-relaxed text-text-tertiary">
        {{ t("gncSeekerCard.envelope.runEvidenceDisclosure") }}
      </p>
    </div>
  </section>
</template>

<style scoped>
.seeker-envelope-container {
  container-name: seeker-envelope;
  container-type: inline-size;
}

/* The instrument lives inside a resizable inspector. Its own width—not the
   browser viewport—decides when the graphs may sit beside their readouts. */
@container seeker-envelope (min-width: 42rem) {
  .seeker-envelope-layout {
    grid-template-columns: minmax(20rem, 1.15fr) minmax(15rem, 0.85fr);
  }
}

@container seeker-envelope (min-width: 30rem) {
  .seeker-evidence-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@container seeker-envelope (min-width: 48rem) {
  .seeker-evidence-grid {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
}
</style>
