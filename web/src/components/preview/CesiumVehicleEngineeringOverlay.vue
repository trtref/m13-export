<script setup lang="ts">
/**
 * Source-backed CP/CG/static-margin instrumentation for the active Cesium
 * authored-vehicle preview.
 *
 * @req SR-DSN-CPCG-MARKER-002
 * @req SR-DSN-CPCG-MARKER-003
 * @req SR-DSN-CPCG-MARKER-004
 */
import { computed } from "vue";

import type { CpCgMarkers, StabilityClass } from "@/composables/useCpCgMarkers";
import { formatStaticMarginCal } from "@/composers/staticMarginState";
import { useI18n } from "@/i18n/useI18n";
import {
  axialPositionPercent,
  separateEngineeringCalloutPercents,
  staticMarginMidpointFromNoseM,
} from "./cesiumVehiclePreviewGeometry";

const props = defineProps<{ markers: CpCgMarkers }>();
const { t, isRtl } = useI18n();

const STABILITY_DOT_CLASS: Record<StabilityClass, string> = {
  unstable: "bg-danger",
  marginal: "bg-warning",
  ok: "bg-success",
  high: "bg-warning",
  "over-stable": "bg-warning",
  unknown: "bg-text-muted",
};

const STABILITY_TEXT_CLASS: Record<StabilityClass, string> = {
  unstable: "text-danger",
  marginal: "text-warning",
  ok: "text-success",
  high: "text-warning",
  "over-stable": "text-warning",
  unknown: "text-text-muted",
};

const stabilityLabel = computed<Record<StabilityClass, string>>(() => ({
  unstable: t("cpCg.stabUnstable"),
  marginal: t("cpCg.stabMarginal"),
  ok: t("cpCg.stabStable"),
  high: t("cpCg.stabHeavy"),
  "over-stable": t("cpCg.stabOverStable"),
  unknown: t("cpCg.stabUnknown"),
}));
const loadingLabel = computed(() =>
  props.markers.worstIsFull ? t("cpCg.wet") : t("cpCg.dry"),
);
const meterUnit = computed(() => t("common.units.meters"));
const caliberUnit = computed(() => t("common.units.calibers"));

function markerPercent(xFromNoseM: number | null): number {
  if (xFromNoseM == null) return 50;
  const value = axialPositionPercent(xFromNoseM, props.markers.refLength_m);
  return value == null ? 50 : Number(value.toFixed(4));
}

const anchorPercents = computed(() => ({
  cp: markerPercent(props.markers.worst.cpFromNose_m),
  cg: markerPercent(props.markers.worst.cgFromNose_m),
  sm: markerPercent(
    staticMarginMidpointFromNoseM(
      props.markers.worst.cpFromNose_m,
      props.markers.worst.cgFromNose_m,
    ),
  ),
}));
const calloutPercents = computed(() =>
  // 13% clears the compact two-line cell at a 375 px viewport while the
  // diagonal leaders retain the exact source-backed body stations.
  separateEngineeringCalloutPercents(anchorPercents.value, 13),
);
const anchorTop = (kind: "cp" | "cg" | "sm") =>
  `${anchorPercents.value[kind]}%`;
const calloutTop = (kind: "cp" | "cg" | "sm") =>
  `${calloutPercents.value[kind]}%`;
</script>

<template>
  <div
    class="pointer-events-none absolute inset-0 z-10 font-mono"
    data-testid="cesium-cp-cg-overlay"
  >
    <svg
      class="absolute inset-0 h-full w-full"
      aria-hidden="true"
    >
      <line
        x1="29%"
        x2="49%"
        :y1="calloutTop('cg')"
        :y2="anchorTop('cg')"
        stroke="rgba(245,158,11,.9)"
        stroke-width="1.75"
        stroke-dasharray="4 4"
      />
      <line
        x1="51%"
        x2="71%"
        :y1="anchorTop('cg')"
        :y2="calloutTop('cg')"
        stroke="rgba(245,158,11,.9)"
        stroke-width="1.75"
        stroke-dasharray="4 4"
      />
      <circle
        cx="49%"
        :cy="anchorTop('cg')"
        r="2.4"
        fill="#f59e0b"
      />
      <circle
        cx="51%"
        :cy="anchorTop('cg')"
        r="2.4"
        fill="#f59e0b"
      />

      <line
        x1="29%"
        x2="49%"
        :y1="calloutTop('sm')"
        :y2="anchorTop('sm')"
        stroke="rgba(148,163,184,.72)"
        stroke-width="1.6"
        stroke-dasharray="4 4"
      />
      <line
        x1="51%"
        x2="71%"
        :y1="anchorTop('sm')"
        :y2="calloutTop('sm')"
        stroke="rgba(148,163,184,.72)"
        stroke-width="1.6"
        stroke-dasharray="4 4"
      />

      <line
        x1="29%"
        x2="49%"
        :y1="calloutTop('cp')"
        :y2="anchorTop('cp')"
        stroke="rgba(34,211,238,.92)"
        stroke-width="1.75"
        stroke-dasharray="4 4"
      />
      <line
        x1="51%"
        x2="71%"
        :y1="anchorTop('cp')"
        :y2="calloutTop('cp')"
        stroke="rgba(34,211,238,.92)"
        stroke-width="1.75"
        stroke-dasharray="4 4"
      />
      <circle
        cx="49%"
        :cy="anchorTop('cp')"
        r="2.4"
        fill="#22d3ee"
      />
      <circle
        cx="51%"
        :cy="anchorTop('cp')"
        r="2.4"
        fill="#22d3ee"
      />
    </svg>

    <div
      class="cesium-callout cesium-callout--value absolute left-0 flex min-h-8 w-[29%] -translate-y-1/2 items-center justify-end gap-1.5 border border-amber-400/35 bg-graphite-deeper/95 px-2 py-1 text-right shadow-panel backdrop-blur-sm"
      :style="{ top: calloutTop('cg') }"
      data-testid="cesium-cg-value"
    >
      <span
        class="cesium-callout__number text-sm font-bold tabular-nums text-text-primary"
      >{{ markers.worst.cgFromNose_m.toFixed(3) }} {{ meterUnit }}</span>
      <span
        class="cesium-callout__loading text-[10px] uppercase text-text-secondary"
      >{{ loadingLabel }}</span>
    </div>
    <div
      class="cesium-callout cesium-callout--label absolute right-0 flex min-h-8 w-[29%] -translate-y-1/2 items-center gap-2 border border-amber-400/50 bg-graphite-deeper/95 px-2 py-1 shadow-panel backdrop-blur-sm"
      :style="{ top: calloutTop('cg') }"
      data-testid="cesium-cg-label"
      :aria-label="`CG · ${t('vehiclePreview.centerOfGravity')}`"
    >
      <span
        class="cesium-callout__dot h-2.5 w-2.5 shrink-0 rounded-full bg-amber-400 shadow-[0_0_10px_rgba(245,158,11,.95)]"
      />
      <span
        class="cesium-callout__symbol text-sm font-bold tracking-[0.14em] text-amber-100"
      >CG</span>
      <span
        class="cesium-callout__descriptor min-w-0 whitespace-normal text-[9px] leading-tight text-text-secondary"
        :class="isRtl ? 'font-display' : 'font-mono'"
      >{{ t('vehiclePreview.centerOfGravity') }}</span>
    </div>

    <div
      class="cesium-callout cesium-callout--value absolute left-0 flex min-h-8 w-[29%] -translate-y-1/2 items-center justify-end gap-1.5 border border-slate-300/30 bg-graphite-deeper/95 px-2 py-1 text-right shadow-panel backdrop-blur-sm"
      :style="{ top: calloutTop('sm') }"
      data-testid="cesium-sm-value"
    >
      <span
        class="cesium-callout__number text-sm font-bold tabular-nums"
        :class="STABILITY_TEXT_CLASS[markers.classification]"
      >{{ formatStaticMarginCal(markers.worst.staticMargin_cal) }} {{ caliberUnit }}</span>
      <span
        class="cesium-callout__loading text-[10px] uppercase text-text-secondary"
      >{{ loadingLabel }}</span>
    </div>
    <div
      class="cesium-callout cesium-callout--label absolute right-0 flex min-h-8 w-[29%] -translate-y-1/2 items-center gap-2 border border-slate-300/35 bg-graphite-deeper/95 px-2 py-1 shadow-panel backdrop-blur-sm"
      :style="{ top: calloutTop('sm') }"
      data-testid="cesium-sm-label"
      :data-classification="markers.classification"
      :aria-label="`SM · ${t('vehiclePreview.staticMargin')} · ${stabilityLabel[markers.classification]}`"
    >
      <span
        class="cesium-callout__dot h-2.5 w-2.5 shrink-0 rounded-full"
        :class="STABILITY_DOT_CLASS[markers.classification]"
      />
      <span
        class="cesium-callout__symbol text-sm font-bold tracking-[0.12em] text-text-primary"
      >SM</span>
      <span
        class="cesium-callout__descriptor min-w-0 whitespace-normal text-[9px] leading-tight text-text-secondary"
        :class="isRtl ? 'font-display' : 'font-mono'"
      >{{ t('vehiclePreview.staticMargin') }}</span>
      <span
        class="cesium-callout__status min-w-0 whitespace-normal text-[10px] font-semibold leading-tight"
        :class="[
          STABILITY_TEXT_CLASS[markers.classification],
          isRtl ? 'font-display' : 'font-mono',
        ]"
      >{{ stabilityLabel[markers.classification] }}</span>
    </div>

    <div
      class="cesium-callout cesium-callout--value absolute left-0 flex min-h-8 w-[29%] -translate-y-1/2 items-center justify-end gap-1.5 border border-cyan-400/30 bg-graphite-deeper/95 px-2 py-1 text-right shadow-panel backdrop-blur-sm"
      :style="{ top: calloutTop('cp') }"
      data-testid="cesium-cp-value"
    >
      <span
        class="cesium-callout__number text-sm font-bold tabular-nums text-text-primary"
      >{{ markers.worst.cpFromNose_m.toFixed(3) }} {{ meterUnit }}</span>
      <span
        class="cesium-callout__loading text-[10px] uppercase text-text-secondary"
      >{{ loadingLabel }}</span>
    </div>
    <div
      class="cesium-callout cesium-callout--label absolute right-0 flex min-h-8 w-[29%] -translate-y-1/2 items-center gap-2 border border-cyan-400/45 bg-graphite-deeper/95 px-2 py-1 shadow-panel backdrop-blur-sm"
      :style="{ top: calloutTop('cp') }"
      data-testid="cesium-cp-label"
      :aria-label="`CP · ${t('vehiclePreview.centerOfPressure')}`"
    >
      <span
        class="cesium-callout__dot h-2.5 w-2.5 shrink-0 rounded-full bg-cyan-400 shadow-[0_0_10px_rgba(34,211,238,.95)]"
      />
      <span
        class="cesium-callout__symbol text-sm font-bold tracking-[0.14em] text-cyan-100"
      >CP</span>
      <span
        class="cesium-callout__descriptor min-w-0 whitespace-normal text-[9px] leading-tight text-text-secondary"
        :class="isRtl ? 'font-display' : 'font-mono'"
      >{{ t('vehiclePreview.centerOfPressure') }}</span>
    </div>
  </div>
</template>

<style scoped>
/* The desktop rail has room for single-line instrument cells. */
.cesium-callout {
  white-space: nowrap;
}

/* At phone width, value + loading state become a deliberate two-line cell.
   The status label remains visible but may wrap, including long Arabic text. */
@media (max-width: 430px) {
  .cesium-callout {
    min-height: 2rem;
    gap: 0.2rem;
    padding: 0.2rem 0.3rem;
  }

  .cesium-callout--value {
    flex-direction: column;
    align-items: flex-end;
    justify-content: center;
    line-height: 1;
  }

  .cesium-callout--label {
    white-space: normal;
  }

  .cesium-callout__number {
    font-size: 0.68rem;
  }

  .cesium-callout__loading,
  .cesium-callout__status {
    font-size: 0.5rem;
    line-height: 1.05;
  }

  .cesium-callout__symbol {
    font-size: 0.7rem;
    letter-spacing: 0.08em;
  }

  .cesium-callout__dot {
    width: 0.45rem;
    height: 0.45rem;
  }
}
</style>
