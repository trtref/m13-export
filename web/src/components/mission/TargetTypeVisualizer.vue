<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { Pause, Play } from "lucide-vue-next";
import { t } from "@/i18n/useI18n";
import type { TargetSpec, TargetType } from "@/types/simulationScenario";

const props = defineProps<{
  targetType: TargetType | null;
  target: TargetSpec | null;
}>();

const matchingTarget = computed<TargetSpec | null>(() => {
  if (!props.targetType || props.target?.type !== props.targetType) return null;
  return props.target;
});

const typeLabel = computed(() =>
  props.targetType
    ? t(`targetTypeBody.visualizer.types.${props.targetType}`)
    : t("targetTypeBody.visualizer.types.unselected"),
);

const statusLabel = computed(() => {
  if (props.targetType === "none") {
    return t("targetTypeBody.visualizer.status.noTarget");
  }
  return matchingTarget.value
    ? t("targetTypeBody.visualizer.status.authored")
    : t("targetTypeBody.visualizer.status.preview");
});

const hasAuthoredStationary = computed(
  () => matchingTarget.value?.type === "stationary",
);
const stationaryRadiusM = computed(() => {
  const target = matchingTarget.value;
  return target?.type === "stationary" &&
    Number.isFinite(target.radius_m) &&
    target.radius_m > 0
    ? target.radius_m
    : null;
});
const stationaryCepM = computed(() => {
  const target = matchingTarget.value;
  return target?.type === "stationary" &&
    Number.isFinite(target.cep_m) &&
    target.cep_m > 0
    ? target.cep_m
    : null;
});

const movingTarget = computed(() =>
  matchingTarget.value?.type === "moving" ? matchingTarget.value : null,
);
const movingSpeedMps = computed(() => {
  const value = movingTarget.value?.speed_mps;
  return typeof value === "number" && Number.isFinite(value) && value >= 0
    ? value
    : null;
});
const movingHeadingDeg = computed(() => {
  const value = movingTarget.value?.heading_deg;
  return typeof value === "number" && Number.isFinite(value)
    ? ((value % 360) + 360) % 360
    : null;
});
const movingVehicleLabel = computed(() => {
  const kind = movingTarget.value?.vehicle;
  return kind
    ? t(`targetTypeBody.visualizer.vehicles.${kind}`)
    : t("targetTypeBody.visualizer.detailsOnNextPage");
});

const areaTarget = computed(() =>
  matchingTarget.value?.type === "area" ? matchingTarget.value : null,
);
const areaShape = computed(() => areaTarget.value?.shape ?? null);
const areaCircleRadiusM = computed(() => {
  const target = areaTarget.value;
  const value = target?.shape === "circle" ? target.geometry[2] : null;
  return typeof value === "number" && Number.isFinite(value) && value > 0
    ? value
    : null;
});

function formatMetric(value: number, decimals = 1): string {
  return Number(value.toFixed(decimals)).toString();
}

const sceneSummary = computed(() => {
  switch (props.targetType) {
    case "stationary":
      return hasAuthoredStationary.value
        ? t("targetTypeBody.visualizer.summary.stationaryAuthored", {
            radius:
              stationaryRadiusM.value === null
                ? t("targetTypeBody.visualizer.notAuthored")
                : `${formatMetric(stationaryRadiusM.value)} m`,
            cep:
              stationaryCepM.value === null
                ? t("targetTypeBody.visualizer.notAuthored")
                : `${formatMetric(stationaryCepM.value)} m`,
          })
        : t("targetTypeBody.visualizer.summary.stationaryPreview");
    case "moving":
      return movingTarget.value
        ? t("targetTypeBody.visualizer.summary.movingAuthored", {
            vehicle: movingVehicleLabel.value,
            speed:
              movingSpeedMps.value === null
                ? t("targetTypeBody.visualizer.notAuthored")
                : `${formatMetric(movingSpeedMps.value)} m/s`,
            heading:
              movingHeadingDeg.value === null
                ? t("targetTypeBody.visualizer.notAuthored")
                : `${formatMetric(movingHeadingDeg.value, 0)}°`,
          })
        : t("targetTypeBody.visualizer.summary.movingPreview");
    case "area":
      return areaTarget.value
        ? t("targetTypeBody.visualizer.summary.areaAuthored", {
            shape: t(
              `targetTypeBody.visualizer.shapes.${areaTarget.value.shape}`,
            ),
          })
        : t("targetTypeBody.visualizer.summary.areaPreview");
    case "none":
      return t("targetTypeBody.visualizer.summary.none");
    default:
      return t("targetTypeBody.visualizer.summary.unselected");
  }
});

const previewProgress = ref(0.46);
const isPlaying = ref(false);
const reducedMotion = ref(false);
let frameId: number | null = null;
let previousTimestamp: number | null = null;
let motionQuery: MediaQueryList | null = null;

const schematicHeadingDeg = computed(() => movingHeadingDeg.value ?? 62);
const movingMarkerY = computed(() => 258 - previewProgress.value * 190);

function cancelPreviewFrame() {
  if (frameId !== null) {
    cancelAnimationFrame(frameId);
    frameId = null;
  }
  previousTimestamp = null;
}

function pausePreview() {
  isPlaying.value = false;
  cancelPreviewFrame();
}

function animate(timestamp: number) {
  if (!isPlaying.value || reducedMotion.value) return;
  if (previousTimestamp !== null) {
    const elapsed = Math.min(100, Math.max(0, timestamp - previousTimestamp));
    previewProgress.value = (previewProgress.value + elapsed / 3600) % 1;
  }
  previousTimestamp = timestamp;
  frameId = requestAnimationFrame(animate);
}

function togglePreview() {
  if (reducedMotion.value) return;
  if (isPlaying.value) {
    pausePreview();
    return;
  }
  isPlaying.value = true;
  previousTimestamp = null;
  frameId = requestAnimationFrame(animate);
}

function handleMotionPreference(event: MediaQueryListEvent) {
  reducedMotion.value = event.matches;
  if (event.matches) pausePreview();
}

watch(
  () => props.targetType,
  () => {
    pausePreview();
    previewProgress.value = 0.46;
  },
);

onMounted(() => {
  motionQuery = window.matchMedia?.("(prefers-reduced-motion: reduce)") ?? null;
  reducedMotion.value = motionQuery?.matches ?? false;
  motionQuery?.addEventListener?.("change", handleMotionPreference);
});

onBeforeUnmount(() => {
  pausePreview();
  motionQuery?.removeEventListener?.("change", handleMotionPreference);
});
</script>

<template>
  <section
    class="target-visualizer"
    data-testid="target-type-visualizer"
    :data-scene="targetType ?? 'unselected'"
  >
    <header class="target-visualizer__header">
      <div class="min-w-0">
        <div class="target-visualizer__eyebrow">
          {{ t("targetTypeBody.visualizer.eyebrow") }}
        </div>
        <div class="target-visualizer__title-row">
          <h3>{{ typeLabel }}</h3>
          <span
            class="target-visualizer__status"
            :class="{
              'target-visualizer__status--authored': matchingTarget,
              'target-visualizer__status--empty': targetType === 'none',
            }"
            data-testid="target-visualizer-status"
          >
            {{ statusLabel }}
          </span>
        </div>
      </div>

      <button
        v-if="targetType === 'moving'"
        type="button"
        class="target-visualizer__play"
        data-testid="target-preview-play"
        :disabled="reducedMotion"
        :aria-label="
          reducedMotion
            ? t('targetTypeBody.visualizer.motionReduced')
            : isPlaying
              ? t('targetTypeBody.visualizer.pausePreview')
              : t('targetTypeBody.visualizer.playPreview')
        "
        :title="
          reducedMotion
            ? t('targetTypeBody.visualizer.motionReduced')
            : undefined
        "
        @click="togglePreview"
      >
        <Pause
          v-if="isPlaying"
          :size="14"
          aria-hidden="true"
        />
        <Play
          v-else
          :size="14"
          aria-hidden="true"
        />
        <span>{{
          isPlaying
            ? t("targetTypeBody.visualizer.pause")
            : t("targetTypeBody.visualizer.preview")
        }}</span>
      </button>
    </header>

    <div
      class="target-visualizer__canvas"
      dir="ltr"
    >
      <svg
        viewBox="0 0 720 320"
        role="img"
        :aria-labelledby="`target-scene-title target-scene-desc`"
        data-testid="target-visualizer-svg"
      >
        <title id="target-scene-title">{{ typeLabel }}</title>
        <desc id="target-scene-desc">{{ sceneSummary }}</desc>
        <defs>
          <pattern
            id="target-grid-small"
            width="24"
            height="24"
            patternUnits="userSpaceOnUse"
          >
            <path
              d="M 24 0 L 0 0 0 24"
              class="grid-line grid-line--small"
            />
          </pattern>
          <pattern
            id="target-grid"
            width="96"
            height="96"
            patternUnits="userSpaceOnUse"
          >
            <rect
              width="96"
              height="96"
              fill="url(#target-grid-small)"
            />
            <path
              d="M 96 0 L 0 0 0 96"
              class="grid-line"
            />
          </pattern>
          <filter
            id="target-glow"
            x="-100%"
            y="-100%"
            width="300%"
            height="300%"
          >
            <feGaussianBlur
              stdDeviation="5"
              result="blur"
            />
            <feMerge>
              <feMergeNode in="blur" />
              <feMergeNode in="SourceGraphic" />
            </feMerge>
          </filter>
        </defs>

        <rect
          width="720"
          height="320"
          class="scene-base"
        />
        <rect
          width="720"
          height="320"
          fill="url(#target-grid)"
        />
        <g
          class="topography"
          aria-hidden="true"
        >
          <path
            d="M-20 260C92 214 112 286 226 244S400 198 500 232s148 23 244-38"
          />
          <path
            d="M-35 281C66 241 122 310 242 266s185-46 272-13 143 12 228-30"
          />
          <path d="M36 56c70 28 132-34 206-5s118 48 194 10 164-20 248 13" />
        </g>
        <path
          class="orientation-tick"
          d="M28 48V28h20M672 28h20v20M28 272v20h20M692 272v20h-20"
        />

        <g
          v-if="targetType === 'stationary'"
          data-testid="target-scene-stationary"
        >
          <circle
            v-if="stationaryRadiusM !== null"
            cx="360"
            cy="156"
            r="76"
            class="point-ring point-ring--radius"
            data-testid="stationary-radius-ring"
          />
          <circle
            v-if="stationaryCepM !== null"
            cx="360"
            cy="156"
            r="45"
            class="point-ring point-ring--cep"
            data-testid="stationary-cep-ring"
          />
          <circle
            cx="360"
            cy="156"
            r="18"
            class="point-pulse"
          />
          <path
            class="crosshair"
            d="M360 103v106M307 156h106"
          />
          <path
            class="point-pin"
            filter="url(#target-glow)"
            d="M360 126c-14 0-25 11-25 25 0 20 25 46 25 46s25-26 25-46c0-14-11-25-25-25Zm0 34a9 9 0 1 1 0-18 9 9 0 0 1 0 18Z"
          />
          <g
            v-if="stationaryRadiusM !== null"
            class="scene-readout"
            transform="translate(472 116)"
          >
            <text class="readout-label">
              {{ t("targetTypeBody.visualizer.radius") }}
            </text>
            <text
              y="24"
              class="readout-value"
              data-testid="stationary-radius-value"
            >
              {{ formatMetric(stationaryRadiusM) }} m
            </text>
          </g>
          <g
            v-if="stationaryCepM !== null"
            class="scene-readout"
            transform="translate(472 176)"
          >
            <text class="readout-label">
              {{ t("targetTypeBody.visualizer.cep") }}
            </text>
            <text
              y="24"
              class="readout-value"
              data-testid="stationary-cep-value"
            >
              {{ formatMetric(stationaryCepM) }} m
            </text>
          </g>
          <text
            v-if="!hasAuthoredStationary"
            x="360"
            y="246"
            text-anchor="middle"
            class="scene-note"
          >
            {{ t("targetTypeBody.visualizer.stationaryPrompt") }}
          </text>
        </g>

        <g
          v-else-if="targetType === 'moving'"
          data-testid="target-scene-moving"
        >
          <g :transform="`rotate(${schematicHeadingDeg} 360 160)`">
            <path
              class="track-line track-line--past"
              d="M360 292V159"
            />
            <path
              class="track-line track-line--future"
              d="M360 154V25"
            />
            <path
              class="future-arrow"
              d="M349 45l11-18 11 18"
            />
            <g
              class="ghost-marker"
              transform="translate(360 238)"
            >
              <path d="M0-13 9 10 0 6-9 10Z" />
            </g>
            <g
              class="ghost-marker ghost-marker--second"
              transform="translate(360 200)"
            >
              <path d="M0-13 9 10 0 6-9 10Z" />
            </g>
            <g
              class="moving-marker"
              :transform="`translate(360 ${movingMarkerY})`"
              data-testid="moving-preview-marker"
            >
              <circle r="22" />
              <path
                d="M0-18 12 13 0 8-12 13Z"
                filter="url(#target-glow)"
              />
            </g>
          </g>
          <g
            class="scene-readout"
            transform="translate(42 58)"
          >
            <text class="readout-label">
              {{ t("targetTypeBody.visualizer.object") }}
            </text>
            <text
              y="24"
              class="readout-value"
              data-testid="moving-vehicle-value"
            >
              {{ movingVehicleLabel }}
            </text>
          </g>
          <g
            v-if="movingSpeedMps !== null"
            class="scene-readout"
            transform="translate(42 132)"
          >
            <text class="readout-label">
              {{ t("targetTypeBody.visualizer.speed") }}
            </text>
            <text
              y="24"
              class="readout-value"
              data-testid="moving-speed-value"
            >
              {{ formatMetric(movingSpeedMps) }} m/s
            </text>
          </g>
          <g
            v-if="movingHeadingDeg !== null"
            class="scene-readout"
            transform="translate(42 206)"
          >
            <text class="readout-label">
              {{ t("targetTypeBody.visualizer.heading") }}
            </text>
            <text
              y="24"
              class="readout-value"
              data-testid="moving-heading-value"
            >
              {{ formatMetric(movingHeadingDeg, 0) }}°
            </text>
          </g>
          <text
            v-if="!movingTarget"
            x="360"
            y="300"
            text-anchor="middle"
            class="scene-note"
          >
            {{ t("targetTypeBody.visualizer.movingPrompt") }}
          </text>
        </g>

        <g
          v-else-if="targetType === 'area'"
          data-testid="target-scene-area"
        >
          <template v-if="areaShape === 'circle'">
            <circle
              cx="360"
              cy="157"
              r="87"
              class="area-fill"
            />
            <circle
              cx="360"
              cy="157"
              r="87"
              class="area-boundary"
            />
            <circle
              cx="360"
              cy="157"
              r="4"
              class="area-centre"
            />
          </template>
          <template v-else-if="areaShape === 'rectangle'">
            <path
              d="M255 88h220v138H255Z"
              class="area-fill"
            />
            <path
              d="M255 88h220v138H255Z"
              class="area-boundary"
            />
          </template>
          <template v-else>
            <path
              d="m255 198 30-104 111-34 91 68-23 104-121 29Z"
              class="area-fill"
            />
            <path
              d="m255 198 30-104 111-34 91 68-23 104-121 29Z"
              class="area-boundary"
            />
          </template>
          <circle
            cx="360"
            cy="157"
            r="4"
            class="area-centre"
          />
          <g
            class="area-corners"
            aria-hidden="true"
          >
            <path d="M230 80V58h22M490 58h22v22M230 234v22h22M512 234v22h-22" />
          </g>
          <g
            class="scene-readout"
            transform="translate(42 58)"
          >
            <text class="readout-label">
              {{ t("targetTypeBody.visualizer.footprint") }}
            </text>
            <text
              y="24"
              class="readout-value"
              data-testid="area-shape-value"
            >
              {{
                areaShape
                  ? t(`targetTypeBody.visualizer.shapes.${areaShape}`)
                  : t("targetTypeBody.visualizer.schematic")
              }}
            </text>
          </g>
          <g
            v-if="areaCircleRadiusM !== null"
            class="scene-readout"
            transform="translate(42 132)"
          >
            <text class="readout-label">
              {{ t("targetTypeBody.visualizer.radius") }}
            </text>
            <text
              y="24"
              class="readout-value"
              data-testid="area-radius-value"
            >
              {{ formatMetric(areaCircleRadiusM) }} m
            </text>
          </g>
          <text
            v-if="!areaTarget"
            x="360"
            y="294"
            text-anchor="middle"
            class="scene-note"
          >
            {{ t("targetTypeBody.visualizer.areaPrompt") }}
          </text>
        </g>

        <g
          v-else-if="targetType === 'none'"
          data-testid="target-scene-none"
        >
          <circle
            cx="360"
            cy="146"
            r="58"
            class="none-orbit"
          />
          <path
            class="none-symbol"
            d="M325 111l70 70M397 146a37 37 0 0 1-53 34M323 146a37 37 0 0 1 53-34"
          />
          <text
            x="360"
            y="232"
            text-anchor="middle"
            class="none-title"
          >
            {{ t("targetTypeBody.visualizer.noTargetTitle") }}
          </text>
          <text
            x="360"
            y="257"
            text-anchor="middle"
            class="scene-note"
          >
            {{ t("targetTypeBody.visualizer.noTargetBody") }}
          </text>
        </g>

        <g
          v-else
          data-testid="target-scene-unselected"
        >
          <path
            class="neutral-reticle"
            d="M314 116V92h24M406 92h24v24M314 204v24h24M430 204v24h-24"
          />
          <circle
            cx="372"
            cy="160"
            r="25"
            class="neutral-orbit"
          />
          <text
            x="372"
            y="246"
            text-anchor="middle"
            class="none-title"
          >
            {{ t("targetTypeBody.visualizer.chooseTitle") }}
          </text>
          <text
            x="372"
            y="271"
            text-anchor="middle"
            class="scene-note"
          >
            {{ t("targetTypeBody.visualizer.chooseBody") }}
          </text>
        </g>

        <text
          x="692"
          y="300"
          text-anchor="end"
          class="preview-stamp"
        >
          {{ t("targetTypeBody.visualizer.previewStamp") }}
        </text>
      </svg>
    </div>

    <div class="target-visualizer__footer">
      <div
        class="target-visualizer__legend"
        :aria-label="t('targetTypeBody.visualizer.legendLabel')"
      >
        <span :class="{ active: targetType === 'stationary' }">
          <i
            class="legend-mark legend-mark--point"
            aria-hidden="true"
          />
          {{ t("targetTypeBody.visualizer.legend.point") }}
        </span>
        <span :class="{ active: targetType === 'moving' }">
          <i
            class="legend-mark legend-mark--track"
            aria-hidden="true"
          />
          {{ t("targetTypeBody.visualizer.legend.track") }}
        </span>
        <span :class="{ active: targetType === 'area' }">
          <i
            class="legend-mark legend-mark--area"
            aria-hidden="true"
          />
          {{ t("targetTypeBody.visualizer.legend.footprint") }}
        </span>
        <span :class="{ active: targetType === 'none' }">
          <i
            class="legend-mark legend-mark--empty"
            aria-hidden="true"
          />
          {{ t("targetTypeBody.visualizer.legend.empty") }}
        </span>
      </div>
      <p data-testid="target-visualizer-disclosure">
        {{ t("targetTypeBody.visualizer.disclosure") }}
      </p>
    </div>
  </section>
</template>

<style scoped>
.target-visualizer {
  /* Tailwind owns the project palette as hex values. These local RGB channels
     let the schematic use alpha composition without introducing a second
     visible palette. */
  --color-line: 35 37 42;
  --color-graphite-elevated: 35 35 38;
  --color-graphite-deeper: 1 1 2;
  --color-text-primary: 247 248 248;
  --color-text-secondary: 194 201 216;
  --color-text-muted: 143 152 166;
  --color-accent: 79 184 214;
  --color-success: 39 166 68;
  --color-warning: 240 191 0;
  overflow: hidden;
  border: 1px solid rgb(var(--color-line) / 0.85);
  border-radius: 0.65rem;
  background: linear-gradient(
    180deg,
    rgb(var(--color-graphite-elevated) / 0.58),
    rgb(var(--color-graphite-deeper) / 0.74)
  );
  box-shadow:
    inset 0 1px 0 rgb(255 255 255 / 0.04),
    0 16px 42px rgb(0 0 0 / 0.2);
}

.target-visualizer__header {
  display: flex;
  min-height: 4.5rem;
  align-items: center;
  justify-content: space-between;
  gap: 1rem;
  padding: 0.9rem 1rem;
  border-bottom: 1px solid rgb(var(--color-line) / 0.7);
}

.target-visualizer__eyebrow {
  margin-bottom: 0.35rem;
  color: rgb(var(--color-text-muted));
  font-size: 0.625rem;
  letter-spacing: 0.13em;
  text-transform: uppercase;
}

.target-visualizer__title-row {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 0.65rem;
  flex-wrap: wrap;
}

.target-visualizer h3 {
  color: rgb(var(--color-text-primary));
  font-family: var(--font-display-sans);
  font-size: 1.05rem;
  font-weight: 400;
  letter-spacing: -0.015em;
}

.target-visualizer__status {
  display: inline-flex;
  align-items: center;
  min-height: 1.35rem;
  border: 1px solid rgb(var(--color-warning) / 0.3);
  border-radius: 0.35rem;
  background: rgb(var(--color-warning) / 0.055);
  padding: 0.1rem 0.45rem;
  color: rgb(var(--color-warning));
  font-size: 0.625rem;
  letter-spacing: 0.04em;
}

.target-visualizer__status--authored {
  border-color: rgb(var(--color-success) / 0.34);
  background: rgb(var(--color-success) / 0.06);
  color: rgb(var(--color-success));
}

.target-visualizer__status--empty {
  border-color: rgb(var(--color-line));
  background: rgb(var(--color-graphite-surface) / 0.45);
  color: rgb(var(--color-text-secondary));
}

.target-visualizer__play {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 0.4rem;
  border: 1px solid rgb(var(--color-accent) / 0.42);
  border-radius: 0.45rem;
  background: rgb(var(--color-accent) / 0.08);
  padding: 0.42rem 0.62rem;
  color: rgb(var(--color-accent));
  font-size: 0.6875rem;
  transition:
    border-color 160ms ease,
    background 160ms ease,
    transform 160ms ease;
}

.target-visualizer__play:hover:not(:disabled) {
  border-color: rgb(var(--color-accent) / 0.75);
  background: rgb(var(--color-accent) / 0.13);
  transform: translateY(-1px);
}

.target-visualizer__play:focus-visible {
  outline: 2px solid rgb(var(--color-accent));
  outline-offset: 3px;
}

.target-visualizer__play:disabled {
  cursor: not-allowed;
  opacity: 0.48;
}

.target-visualizer__canvas {
  position: relative;
  width: 100%;
  aspect-ratio: 2.25 / 1;
  min-height: 13rem;
  max-height: 20rem;
  background: #080d11;
}

.target-visualizer__canvas svg {
  display: block;
  width: 100%;
  height: 100%;
}

.scene-base {
  fill: #080d11;
}
.grid-line {
  fill: none;
  stroke: rgb(73 127 143 / 0.16);
  stroke-width: 0.8;
}
.grid-line--small {
  stroke: rgb(69 116 129 / 0.075);
  stroke-width: 0.55;
}
.topography {
  fill: none;
  stroke: rgb(94 147 158 / 0.11);
  stroke-width: 1;
}
.orientation-tick {
  fill: none;
  stroke: rgb(100 180 199 / 0.3);
  stroke-width: 1;
}
.crosshair {
  fill: none;
  stroke: rgb(var(--color-accent) / 0.42);
  stroke-width: 1;
  stroke-dasharray: 3 5;
}
.point-pulse {
  fill: rgb(var(--color-accent) / 0.06);
  stroke: rgb(var(--color-accent) / 0.2);
  stroke-width: 1;
}
.point-pin {
  fill: rgb(var(--color-accent));
}
.point-ring {
  fill: none;
  stroke-width: 1.2;
}
.point-ring--radius {
  stroke: rgb(var(--color-accent) / 0.48);
  stroke-dasharray: 5 5;
}
.point-ring--cep {
  stroke: rgb(var(--color-success) / 0.6);
  stroke-dasharray: 2 4;
}
.track-line {
  fill: none;
  stroke-width: 1.5;
}
.track-line--past {
  stroke: rgb(var(--color-accent) / 0.55);
}
.track-line--future {
  stroke: rgb(var(--color-accent) / 0.42);
  stroke-dasharray: 7 7;
}
.future-arrow {
  fill: none;
  stroke: rgb(var(--color-accent) / 0.72);
  stroke-width: 1.5;
}
.ghost-marker path {
  fill: rgb(var(--color-accent) / 0.15);
}
.ghost-marker--second path {
  fill: rgb(var(--color-accent) / 0.28);
}
.moving-marker circle {
  fill: rgb(var(--color-accent) / 0.08);
  stroke: rgb(var(--color-accent) / 0.28);
}
.moving-marker path {
  fill: rgb(var(--color-accent));
}
.area-fill {
  fill: rgb(var(--color-accent) / 0.1);
}
.area-boundary {
  fill: none;
  stroke: rgb(var(--color-accent) / 0.76);
  stroke-width: 1.6;
  stroke-dasharray: 7 5;
}
.area-centre {
  fill: rgb(var(--color-success));
}
.area-corners {
  fill: none;
  stroke: rgb(var(--color-accent) / 0.35);
  stroke-width: 1;
}
.none-orbit,
.neutral-orbit {
  fill: none;
  stroke: rgb(var(--color-text-muted) / 0.3);
  stroke-width: 1;
  stroke-dasharray: 3 6;
}
.none-symbol {
  fill: none;
  stroke: rgb(var(--color-text-secondary) / 0.78);
  stroke-width: 2;
}
.neutral-reticle {
  fill: none;
  stroke: rgb(var(--color-accent) / 0.33);
  stroke-width: 1.1;
}
.scene-readout text {
  direction: ltr;
  unicode-bidi: plaintext;
}
.readout-label {
  fill: rgb(var(--color-text-muted));
  font-size: 10px;
  letter-spacing: 1.2px;
  text-transform: uppercase;
}
.readout-value {
  fill: rgb(var(--color-text-primary));
  font-family: var(--font-mono);
  font-size: 14px;
}
.scene-note {
  fill: rgb(var(--color-text-muted));
  font-size: 11px;
  letter-spacing: 0.35px;
}
.none-title {
  fill: rgb(var(--color-text-secondary));
  font-family: var(--font-display-sans);
  font-size: 16px;
}
.preview-stamp {
  fill: rgb(var(--color-text-muted) / 0.62);
  font-size: 9px;
  letter-spacing: 1px;
}

.target-visualizer__footer {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(12rem, 0.8fr);
  align-items: center;
  gap: 1rem;
  padding: 0.75rem 1rem;
  border-top: 1px solid rgb(var(--color-line) / 0.68);
}

.target-visualizer__legend {
  display: flex;
  min-width: 0;
  flex-wrap: wrap;
  gap: 0.45rem 0.9rem;
}

.target-visualizer__legend span {
  display: inline-flex;
  align-items: center;
  gap: 0.38rem;
  color: rgb(var(--color-text-muted));
  font-size: 0.625rem;
  transition: color 160ms ease;
}

.target-visualizer__legend span.active {
  color: rgb(var(--color-accent));
}
.legend-mark {
  display: inline-block;
  width: 0.65rem;
  height: 0.65rem;
  border: 1px solid currentColor;
}
.legend-mark--point {
  border-radius: 50%;
  box-shadow: inset 0 0 0 2px #080d11;
  background: currentColor;
}
.legend-mark--track {
  width: 0.8rem;
  height: 0.35rem;
  border-width: 0 0 1px;
  border-style: dashed;
}
.legend-mark--area {
  background: rgb(var(--color-accent) / 0.08);
}
.legend-mark--empty {
  border-radius: 50%;
  position: relative;
}
.legend-mark--empty::after {
  content: "";
  position: absolute;
  inset: 45% -2px auto;
  border-top: 1px solid currentColor;
  transform: rotate(45deg);
}
.target-visualizer__footer p {
  color: rgb(var(--color-text-muted));
  font-size: 0.625rem;
  line-height: 1.55;
  text-align: end;
}

@media (max-width: 640px) {
  .target-visualizer__header {
    align-items: flex-start;
    flex-wrap: wrap;
  }
  .target-visualizer__canvas {
    aspect-ratio: 1.55 / 1;
    min-height: 15rem;
  }
  .target-visualizer__footer {
    grid-template-columns: 1fr;
  }
  .target-visualizer__footer p {
    text-align: start;
  }
  .readout-label {
    font-size: 15px;
  }
  .readout-value {
    font-size: 20px;
  }
  .scene-note {
    font-size: 16px;
  }
  .none-title {
    font-size: 22px;
  }
  .preview-stamp {
    font-size: 13px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .target-visualizer__play,
  .target-visualizer__legend span {
    transition: none;
  }
}
</style>
