<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { Pause, Play } from "lucide-vue-next";

import { t } from "@/i18n/useI18n";
import type { MassPropertiesSpec } from "@/types/vehicle";

const props = defineProps<{
  massProperties: MassPropertiesSpec;
  stageIdentity: string;
  stageName: string;
  stageNumber: number;
  bodyLengthM?: number | null;
  burnDurationS?: number | null;
  unpowered: boolean;
}>();

const NORMALIZED_PLAYBACK_DURATION_MS = 6000;
const EPSILON = 1e-9;
const ROCKET_NOSE_X = 710;
const ROCKET_TAIL_X = 50;
const ROCKET_SPAN_PX = ROCKET_NOSE_X - ROCKET_TAIL_X;
const CHART_LEFT_X = 34;
const CHART_RIGHT_X = 746;
const CHART_SPAN_PX = CHART_RIGHT_X - CHART_LEFT_X;

const progress = ref(0);
const playing = ref(false);
const reducedMotion = ref(false);
let animationFrame: number | null = null;
let previousTimestamp: number | null = null;
let motionQuery: MediaQueryList | null = null;

const rawValues = computed(() => [
  props.massProperties.wet.mass_kg,
  props.massProperties.wet.cg_x_m,
  ...props.massProperties.wet.inertia_kgm2,
  props.massProperties.dry.mass_kg,
  props.massProperties.dry.cg_x_m,
  ...props.massProperties.dry.inertia_kgm2,
]);

const validAnchors = computed(() =>
  rawValues.value.every((value) => Number.isFinite(value) && value >= 0),
);

function finiteOrZero(value: number): number {
  return Number.isFinite(value) && value >= 0 ? value : 0;
}

const wet = computed(() => ({
  mass: finiteOrZero(props.massProperties.wet.mass_kg),
  cg: finiteOrZero(props.massProperties.wet.cg_x_m),
  inertia: props.massProperties.wet.inertia_kgm2.map(finiteOrZero) as [
    number,
    number,
    number,
  ],
}));

const dry = computed(() => ({
  mass: finiteOrZero(props.massProperties.dry.mass_kg),
  cg: finiteOrZero(props.massProperties.dry.cg_x_m),
  inertia: props.massProperties.dry.inertia_kgm2.map(finiteOrZero) as [
    number,
    number,
    number,
  ],
}));

function mix(start: number, end: number): number {
  return start + (end - start) * progress.value;
}

const current = computed(() => ({
  mass: mix(wet.value.mass, dry.value.mass),
  cg: mix(wet.value.cg, dry.value.cg),
  inertia: wet.value.inertia.map((value, index) =>
    mix(value, dry.value.inertia[index] ?? value),
  ) as [number, number, number],
}));

const anchorsDiffer = computed(() =>
  rawValues.value
    .slice(0, 5)
    .some(
      (value, index) =>
        Math.abs(value - (rawValues.value[index + 5] ?? value)) > EPSILON,
    ),
);

const validBurnDurationS = computed(() => {
  const duration = props.burnDurationS;
  return duration != null && Number.isFinite(duration) && duration > 0
    ? duration
    : null;
});

const canTransition = computed(
  () =>
    validAnchors.value &&
    !props.unpowered &&
    anchorsDiffer.value &&
    wet.value.mass > dry.value.mass,
);

const stateMessageKey = computed(() => {
  if (!validAnchors.value) return "invalid";
  if (props.unpowered) return "unpowered";
  if (!anchorsDiffer.value) return "equalAnchors";
  if (wet.value.mass <= dry.value.mass) return "invalidDepletion";
  if (validBurnDurationS.value == null) return "normalized";
  return "timed";
});

const sourceDisclosure = computed(() =>
  t(`massBody.evolution.states.${stateMessageKey.value}`, {
    duration: validBurnDurationS.value?.toFixed(2) ?? "—",
  }),
);

const currentTimeLabel = computed(() => {
  if (validBurnDurationS.value == null) {
    return t("massBody.evolution.progressPercent", {
      value: Math.round(progress.value * 100),
    });
  }
  return t("massBody.evolution.progressTime", {
    current: (progress.value * validBurnDurationS.value).toFixed(2),
    total: validBurnDurationS.value.toFixed(2),
  });
});

const sliderMax = computed(() => validBurnDurationS.value ?? 100);
const sliderValue = computed(() =>
  validBurnDurationS.value == null
    ? progress.value * 100
    : progress.value * validBurnDurationS.value,
);

function setSliderValue(event: Event): void {
  const value = Number((event.target as HTMLInputElement).value);
  if (!Number.isFinite(value) || sliderMax.value <= 0) return;
  progress.value = Math.min(1, Math.max(0, value / sliderMax.value));
}

function stopPlayback(): void {
  playing.value = false;
  previousTimestamp = null;
  if (animationFrame !== null) cancelAnimationFrame(animationFrame);
  animationFrame = null;
}

function animate(timestamp: number): void {
  if (!playing.value) return;
  if (previousTimestamp !== null) {
    const elapsedMs = Math.max(0, timestamp - previousTimestamp);
    const playbackDurationMs =
      validBurnDurationS.value == null
        ? NORMALIZED_PLAYBACK_DURATION_MS
        : validBurnDurationS.value * 1000;
    progress.value = Math.min(
      1,
      progress.value + elapsedMs / playbackDurationMs,
    );
  }
  previousTimestamp = timestamp;
  if (progress.value >= 1) {
    stopPlayback();
    return;
  }
  animationFrame = requestAnimationFrame(animate);
}

function togglePlayback(): void {
  if (!canTransition.value || reducedMotion.value) return;
  if (playing.value) {
    stopPlayback();
    return;
  }
  if (progress.value >= 1) progress.value = 0;
  playing.value = true;
  previousTimestamp = null;
  animationFrame = requestAnimationFrame(animate);
}

function resetToWet(): void {
  stopPlayback();
  progress.value = 0;
}

function handleMotionPreference(event: MediaQueryListEvent): void {
  reducedMotion.value = event.matches;
  if (event.matches) stopPlayback();
}

watch(() => props.stageIdentity, resetToWet);
watch(
  () => [props.unpowered, validAnchors.value, wet.value.mass, dry.value.mass],
  () => {
    if (!canTransition.value) resetToWet();
  },
);

onMounted(() => {
  motionQuery = window.matchMedia?.("(prefers-reduced-motion: reduce)") ?? null;
  reducedMotion.value = motionQuery?.matches ?? false;
  motionQuery?.addEventListener?.("change", handleMotionPreference);
});

onBeforeUnmount(() => {
  stopPlayback();
  motionQuery?.removeEventListener?.("change", handleMotionPreference);
});

const propellantFillWidth = computed(() =>
  Math.max(0, 318 * (1 - progress.value)),
);

const hasValidBodyLength = computed(
  () =>
    props.bodyLengthM != null &&
    Number.isFinite(props.bodyLengthM) &&
    props.bodyLengthM > 0,
);

function cgMarkerX(value: number): number {
  if (hasValidBodyLength.value) {
    const ratio = value / (props.bodyLengthM as number);
    return ROCKET_NOSE_X - Math.min(1, Math.max(0, ratio)) * ROCKET_SPAN_PX;
  }
  const low = Math.min(wet.value.cg, dry.value.cg);
  const high = Math.max(wet.value.cg, dry.value.cg);
  const ratio = high - low > EPSILON ? (value - low) / (high - low) : 0.5;
  return 430 - Math.min(1, Math.max(0, ratio)) * 170;
}

const wetCgX = computed(() => cgMarkerX(wet.value.cg));
const dryCgX = computed(() => cgMarkerX(dry.value.cg));
const currentCgX = computed(() => cgMarkerX(current.value.cg));
const cursorX = computed(() => CHART_LEFT_X + progress.value * CHART_SPAN_PX);

function normalizedY(
  value: number,
  start: number,
  end: number,
  top: number,
  bottom: number,
): number {
  const low = Math.min(start, end);
  const high = Math.max(start, end);
  if (high - low <= EPSILON) return (top + bottom) / 2;
  const ratio = (value - low) / (high - low);
  return bottom - ratio * (bottom - top);
}

const massStartY = computed(() =>
  normalizedY(wet.value.mass, wet.value.mass, dry.value.mass, 22, 72),
);
const massEndY = computed(() =>
  normalizedY(dry.value.mass, wet.value.mass, dry.value.mass, 22, 72),
);
const massCurrentY = computed(() =>
  normalizedY(current.value.mass, wet.value.mass, dry.value.mass, 22, 72),
);
const cgStartY = computed(() =>
  normalizedY(wet.value.cg, wet.value.cg, dry.value.cg, 104, 154),
);
const cgEndY = computed(() =>
  normalizedY(dry.value.cg, wet.value.cg, dry.value.cg, 104, 154),
);
const cgCurrentY = computed(() =>
  normalizedY(current.value.cg, wet.value.cg, dry.value.cg, 104, 154),
);

const inertiaExtent = computed(() => {
  const values = [...wet.value.inertia, ...dry.value.inertia];
  return { min: Math.min(...values), max: Math.max(...values) };
});

function inertiaY(value: number): number {
  const { min, max } = inertiaExtent.value;
  if (max - min <= EPSILON) return 55;
  return 86 - ((value - min) / (max - min)) * 60;
}

function inertiaPath(index: number): string {
  return `M ${CHART_LEFT_X} ${inertiaY(wet.value.inertia[index] ?? 0).toFixed(2)} L ${CHART_RIGHT_X} ${inertiaY(dry.value.inertia[index] ?? 0).toFixed(2)}`;
}

function formatted(value: number, digits: number): string {
  return validAnchors.value ? value.toFixed(digits) : "—";
}

const accessibleSummary = computed(() =>
  t("massBody.evolution.accessibleSummary", {
    stage: props.stageName,
    progress: Math.round(progress.value * 100),
    mass: formatted(current.value.mass, 2),
    cg: formatted(current.value.cg, 3),
    ixx: formatted(current.value.inertia[0], 3),
    iyy: formatted(current.value.inertia[1], 3),
    izz: formatted(current.value.inertia[2], 3),
  }),
);
</script>

<template>
  <section
    class="mass-evolution"
    :data-state="stateMessageKey"
    :data-progress="progress.toFixed(4)"
    data-testid="mass-properties-evolution"
  >
    <header class="mass-evolution__header">
      <div>
        <p class="mass-evolution__eyebrow">
          {{ t("massBody.evolution.eyebrow") }}
        </p>
        <h3>{{ t("massBody.evolution.title") }}</h3>
      </div>
      <span
        class="mass-evolution__stage"
        data-testid="mass-evolution-stage"
      >
        {{
          t("massBody.evolution.stageIdentity", {
            number: stageNumber,
            name: stageName,
          })
        }}
      </span>
    </header>

    <p
      class="mass-evolution__disclosure"
      data-testid="mass-evolution-disclosure"
    >
      <span>{{ t("massBody.evolution.sourceChip") }}</span>
      {{ sourceDisclosure }}
      {{ t("massBody.evolution.runtimeCaveat") }}
    </p>

    <div class="mass-evolution__cutaway">
      <div class="mass-evolution__plot-heading">
        <span>{{ t("massBody.evolution.cutawayTitle") }}</span>
        <span>{{ t("massBody.evolution.notToScale") }}</span>
      </div>
      <svg
        viewBox="0 0 760 154"
        role="img"
        dir="ltr"
        data-testid="mass-evolution-cutaway"
        :aria-labelledby="`mass-cutaway-title-${stageNumber} mass-cutaway-desc-${stageNumber}`"
      >
        <title :id="`mass-cutaway-title-${stageNumber}`">
          {{ t("massBody.evolution.cutawayTitle") }}
        </title>
        <desc :id="`mass-cutaway-desc-${stageNumber}`">
          {{ accessibleSummary }}
        </desc>
        <defs>
          <clipPath :id="`mass-propellant-clip-${stageNumber}`">
            <rect
              x="188"
              y="47"
              width="318"
              height="48"
              rx="4"
            />
          </clipPath>
          <pattern
            :id="`mass-hatch-${stageNumber}`"
            width="7"
            height="7"
            patternUnits="userSpaceOnUse"
            patternTransform="rotate(45)"
          >
            <line
              x1="0"
              y1="0"
              x2="0"
              y2="7"
              stroke="#73808a"
              stroke-width="2"
              opacity="0.25"
            />
          </pattern>
        </defs>

        <line
          x1="38"
          y1="72"
          x2="722"
          y2="72"
          stroke="#273038"
          stroke-dasharray="4 6"
        />
        <path
          d="M 52 40 L 600 40 Q 654 40 710 72 Q 654 104 600 104 L 52 104 Z"
          fill="#141a1f"
          stroke="#53616b"
          stroke-width="1.5"
        />
        <path
          d="M 52 40 L 26 28 L 74 40 Z M 52 104 L 26 116 L 74 104 Z"
          fill="#1b242a"
          stroke="#53616b"
        />
        <rect
          x="70"
          y="47"
          width="100"
          height="48"
          rx="4"
          fill="#202930"
          stroke="#40505b"
        />
        <rect
          x="188"
          y="47"
          width="318"
          height="48"
          rx="4"
          fill="#101519"
          stroke="#34414a"
        />
        <rect
          x="188"
          y="47"
          :width="propellantFillWidth"
          height="48"
          rx="4"
          fill="rgba(79,184,214,0.31)"
          stroke="#4fb8d6"
          :clip-path="`url(#mass-propellant-clip-${stageNumber})`"
          data-testid="mass-evolution-propellant"
        />
        <rect
          x="526"
          y="47"
          width="104"
          height="48"
          rx="4"
          :fill="`url(#mass-hatch-${stageNumber})`"
          stroke="#43515a"
        />
        <path
          d="M 630 47 Q 675 50 710 72 Q 675 94 630 95 Z"
          fill="#222b31"
          stroke="#52616a"
        />

        <text
          x="120"
          y="76"
          text-anchor="middle"
          class="mass-evolution__svg-label"
        >
          {{ t("massBody.evolution.structure") }}
        </text>
        <text
          x="347"
          y="76"
          text-anchor="middle"
          class="mass-evolution__svg-label"
        >
          {{ t("massBody.evolution.propellant") }}
        </text>
        <text
          x="578"
          y="76"
          text-anchor="middle"
          class="mass-evolution__svg-label"
        >
          {{ t("massBody.evolution.payload") }}
        </text>

        <g :transform="`translate(${wetCgX.toFixed(2)} 0)`">
          <line
            y1="30"
            y2="116"
            stroke="#4fb8d6"
            stroke-dasharray="3 4"
            opacity="0.55"
          />
          <circle
            cy="28"
            r="4"
            fill="#4fb8d6"
          />
        </g>
        <g :transform="`translate(${dryCgX.toFixed(2)} 0)`">
          <line
            y1="30"
            y2="116"
            stroke="#35b968"
            stroke-dasharray="3 4"
            opacity="0.55"
          />
          <circle
            cy="28"
            r="4"
            fill="#35b968"
          />
        </g>
        <g
          :transform="`translate(${currentCgX.toFixed(2)} 0)`"
          data-testid="mass-evolution-current-cg"
        >
          <line
            y1="19"
            y2="126"
            stroke="#f4f7f8"
            stroke-width="1.5"
          />
          <path
            d="M -5 19 L 5 19 L 0 27 Z"
            fill="#f4f7f8"
          />
          <circle
            cy="72"
            r="6"
            fill="#0d1215"
            stroke="#f4f7f8"
            stroke-width="2"
          />
        </g>
        <text
          :x="wetCgX"
          y="139"
          text-anchor="middle"
          class="mass-evolution__cg-label mass-evolution__cg-label--wet"
        >
          {{ t("massBody.evolution.cgWet") }}
        </text>
        <text
          :x="dryCgX"
          y="150"
          text-anchor="middle"
          class="mass-evolution__cg-label mass-evolution__cg-label--dry"
        >
          {{ t("massBody.evolution.cgDry") }}
        </text>
      </svg>
    </div>

    <div
      class="mass-evolution__readout"
      aria-live="polite"
      aria-atomic="true"
      data-testid="mass-evolution-readout"
    >
      <div>
        <span>{{ t("massBody.evolution.mass") }}</span><strong>{{ formatted(current.mass, 2) }} <small>kg</small></strong>
      </div>
      <div>
        <span>{{ t("massBody.evolution.cg") }}</span><strong>{{ formatted(current.cg, 3) }} <small>m</small></strong>
      </div>
      <div>
        <span>Ixx</span><strong>{{ formatted(current.inertia[0], 3) }} <small>kg·m²</small></strong>
      </div>
      <div>
        <span>Iyy</span><strong>{{ formatted(current.inertia[1], 3) }} <small>kg·m²</small></strong>
      </div>
      <div>
        <span>Izz</span><strong>{{ formatted(current.inertia[2], 3) }} <small>kg·m²</small></strong>
      </div>
    </div>

    <div
      class="mass-evolution__charts"
      data-testid="mass-evolution-charts"
    >
      <figure>
        <figcaption>
          <span>{{ t("massBody.evolution.massCgChart") }}</span>
          <small>{{ t("massBody.evolution.separateBands") }}</small>
        </figcaption>
        <svg
          viewBox="0 0 760 176"
          role="img"
          dir="ltr"
          data-testid="mass-evolution-mass-cg-chart"
          :aria-label="t('massBody.evolution.massCgChartAria')"
        >
          <path
            d="M 34 82 H 746 M 34 164 H 746"
            stroke="#29343b"
          />
          <path
            :d="`M ${CHART_LEFT_X} ${massStartY} L ${CHART_RIGHT_X} ${massEndY}`"
            fill="none"
            stroke="#4fb8d6"
            stroke-width="2.5"
          />
          <path
            :d="`M ${CHART_LEFT_X} ${cgStartY} L ${CHART_RIGHT_X} ${cgEndY}`"
            fill="none"
            stroke="#35b968"
            stroke-width="2.5"
          />
          <line
            :x1="cursorX"
            y1="12"
            :x2="cursorX"
            y2="164"
            stroke="#eaf1f4"
            stroke-dasharray="3 4"
            opacity="0.72"
          />
          <circle
            :cx="cursorX"
            :cy="massCurrentY"
            r="4.5"
            fill="#4fb8d6"
            stroke="#d9f6ff"
          />
          <circle
            :cx="cursorX"
            :cy="cgCurrentY"
            r="4.5"
            fill="#35b968"
            stroke="#ddffe8"
          />
          <text
            x="42"
            y="18"
            class="mass-evolution__band-label"
          >
            {{ t("massBody.evolution.massAxis") }}
          </text>
          <text
            x="42"
            y="100"
            class="mass-evolution__band-label"
          >
            {{ t("massBody.evolution.cgAxis") }}
          </text>
        </svg>
      </figure>

      <figure>
        <figcaption>
          <span>{{ t("massBody.evolution.inertiaChart") }}</span>
          <small>kg·m²</small>
        </figcaption>
        <svg
          viewBox="0 0 760 104"
          role="img"
          dir="ltr"
          data-testid="mass-evolution-inertia-chart"
          :aria-label="t('massBody.evolution.inertiaChartAria')"
        >
          <path
            d="M 34 92 H 746"
            stroke="#29343b"
          />
          <path
            v-for="(_, index) in wet.inertia"
            :key="index"
            :d="inertiaPath(index)"
            fill="none"
            :stroke="['#4fb8d6', '#d7a84c', '#b37adf'][index]"
            stroke-width="2"
          />
          <line
            :x1="cursorX"
            y1="12"
            :x2="cursorX"
            y2="92"
            stroke="#eaf1f4"
            stroke-dasharray="3 4"
            opacity="0.72"
          />
          <circle
            v-for="(value, index) in current.inertia"
            :key="`cursor-${index}`"
            :cx="cursorX"
            :cy="inertiaY(value)"
            r="4"
            :fill="['#4fb8d6', '#d7a84c', '#b37adf'][index]"
          />
          <text
            x="42"
            y="16"
            class="mass-evolution__band-label"
          >Ixx</text>
          <text
            x="82"
            y="16"
            class="mass-evolution__band-label mass-evolution__band-label--iyy"
          >
            Iyy
          </text>
          <text
            x="122"
            y="16"
            class="mass-evolution__band-label mass-evolution__band-label--izz"
          >
            Izz
          </text>
        </svg>
      </figure>
    </div>

    <div
      class="mass-evolution__controls"
      data-testid="mass-evolution-controls"
    >
      <button
        type="button"
        :disabled="!canTransition || reducedMotion"
        :aria-label="
          t(
            playing
              ? 'massBody.evolution.pauseAria'
              : 'massBody.evolution.playAria',
          )
        "
        :title="
          reducedMotion ? t('massBody.evolution.reducedMotion') : undefined
        "
        data-testid="mass-evolution-play"
        @click="togglePlayback"
      >
        <Pause
          v-if="playing"
          :size="15"
          aria-hidden="true"
        />
        <Play
          v-else
          :size="15"
          aria-hidden="true"
        />
      </button>
      <span class="mass-evolution__endpoint">{{
        t("massBody.evolution.wet")
      }}</span>
      <input
        type="range"
        min="0"
        :max="sliderMax"
        step="any"
        :value="sliderValue"
        :disabled="!canTransition"
        :aria-label="t('massBody.evolution.scrubberAria')"
        data-testid="mass-evolution-scrubber"
        @input="setSliderValue"
      >
      <span class="mass-evolution__endpoint">{{
        t("massBody.evolution.dry")
      }}</span>
      <output>{{ currentTimeLabel }}</output>
      <span class="mass-evolution__speed">1×</span>
    </div>
  </section>
</template>

<style scoped>
.mass-evolution {
  overflow: hidden;
  border: 1px solid rgb(79 184 214 / 0.28);
  border-radius: 0.65rem;
  background:
    linear-gradient(180deg, rgb(79 184 214 / 0.065), transparent 35%),
    rgb(12 16 19 / 0.76);
  box-shadow:
    inset 0 1px rgb(255 255 255 / 0.055),
    0 18px 48px rgb(0 0 0 / 0.22);
}

.mass-evolution__header,
.mass-evolution__controls,
.mass-evolution__plot-heading {
  display: flex;
  align-items: center;
}

.mass-evolution__header {
  justify-content: space-between;
  gap: 1rem;
  padding: 1rem 1.1rem 0.7rem;
}

.mass-evolution__eyebrow {
  color: #4fb8d6;
  font-size: 0.625rem;
  font-weight: 600;
  letter-spacing: 0.15em;
  text-transform: uppercase;
}

.mass-evolution h3 {
  margin-top: 0.18rem;
  color: #eef3f5;
  font-size: 0.93rem;
  font-weight: 560;
}

.mass-evolution__stage,
.mass-evolution__speed {
  flex: none;
  border: 1px solid rgb(79 184 214 / 0.28);
  border-radius: 0.3rem;
  background: rgb(79 184 214 / 0.075);
  color: #9fd9e9;
  padding: 0.3rem 0.48rem;
  font:
    500 0.625rem/1.2 ui-monospace,
    SFMono-Regular,
    Menlo,
    monospace;
}

.mass-evolution__disclosure {
  margin: 0 1.1rem 0.9rem;
  color: #8e9ba4;
  font-size: 0.675rem;
  line-height: 1.55;
}

.mass-evolution__disclosure span {
  display: inline-block;
  margin-inline-end: 0.35rem;
  border-radius: 0.25rem;
  background: rgb(53 185 104 / 0.11);
  color: #74d598;
  padding: 0.12rem 0.32rem;
  font-weight: 600;
}

.mass-evolution__cutaway,
.mass-evolution__charts figure {
  border-block: 1px solid rgb(100 118 128 / 0.16);
  background: rgb(4 8 10 / 0.34);
}

.mass-evolution__plot-heading,
.mass-evolution__charts figcaption {
  justify-content: space-between;
  gap: 1rem;
  padding: 0.55rem 1rem 0;
  color: #cbd5da;
  font-size: 0.68rem;
  font-weight: 600;
}

.mass-evolution__plot-heading span:last-child,
.mass-evolution__charts figcaption small {
  color: #74828b;
  font:
    400 0.58rem/1.3 ui-monospace,
    SFMono-Regular,
    Menlo,
    monospace;
}

.mass-evolution svg {
  display: block;
  width: 100%;
  height: auto;
}

.mass-evolution__svg-label,
.mass-evolution__band-label,
.mass-evolution__cg-label {
  fill: #87959e;
  font:
    500 9px ui-monospace,
    SFMono-Regular,
    Menlo,
    monospace;
  letter-spacing: 0.05em;
}

.mass-evolution__cg-label {
  font-size: 8px;
}

.mass-evolution__cg-label--wet {
  fill: #77d4ed;
}
.mass-evolution__cg-label--dry {
  fill: #6fd494;
}
.mass-evolution__band-label--iyy {
  fill: #d7a84c;
}
.mass-evolution__band-label--izz {
  fill: #b37adf;
}

.mass-evolution__readout {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 1px;
  background: rgb(100 118 128 / 0.15);
}

.mass-evolution__readout > div {
  min-width: 0;
  background: #0e1316;
  padding: 0.7rem 0.75rem;
}

.mass-evolution__readout span {
  display: block;
  overflow: hidden;
  color: #74828b;
  font-size: 0.58rem;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mass-evolution__readout strong {
  display: block;
  margin-top: 0.2rem;
  color: #eef3f5;
  font:
    500 0.78rem/1.2 ui-monospace,
    SFMono-Regular,
    Menlo,
    monospace;
}

.mass-evolution__readout small {
  color: #74828b;
  font-size: 0.56rem;
  font-weight: 400;
}

.mass-evolution__charts {
  display: grid;
  grid-template-columns: minmax(0, 1.55fr) minmax(0, 1fr);
}

.mass-evolution__charts figure {
  margin: 0;
  border-block-start: 0;
}

.mass-evolution__charts figure + figure {
  border-inline-start: 1px solid rgb(100 118 128 / 0.16);
}

.mass-evolution__charts figcaption {
  display: flex;
  align-items: baseline;
}

.mass-evolution__controls {
  gap: 0.65rem;
  padding: 0.8rem 1rem;
}

.mass-evolution__controls button {
  display: grid;
  flex: none;
  width: 2rem;
  height: 2rem;
  place-items: center;
  border: 1px solid rgb(79 184 214 / 0.45);
  border-radius: 50%;
  background: rgb(79 184 214 / 0.1);
  color: #7cd3eb;
  transition:
    border-color 160ms ease,
    background 160ms ease,
    transform 160ms ease;
}

.mass-evolution__controls button:not(:disabled):hover {
  border-color: #4fb8d6;
  background: rgb(79 184 214 / 0.18);
  transform: translateY(-1px);
}

.mass-evolution__controls button:focus-visible,
.mass-evolution__controls input:focus-visible {
  outline: 2px solid rgb(79 184 214 / 0.65);
  outline-offset: 2px;
}

.mass-evolution__controls button:disabled,
.mass-evolution__controls input:disabled {
  cursor: not-allowed;
  opacity: 0.38;
}

.mass-evolution__controls input {
  min-width: 4rem;
  flex: 1 1 auto;
  accent-color: #4fb8d6;
}

.mass-evolution__endpoint,
.mass-evolution__controls output {
  flex: none;
  color: #8d9aa2;
  font:
    500 0.62rem/1.2 ui-monospace,
    SFMono-Regular,
    Menlo,
    monospace;
}

.mass-evolution__controls output {
  min-width: 7rem;
  color: #d9e4e8;
  text-align: end;
}

@media (max-width: 640px) {
  .mass-evolution__header {
    align-items: flex-start;
  }

  .mass-evolution__stage {
    max-width: 48%;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .mass-evolution__readout {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .mass-evolution__readout > div:last-child {
    grid-column: span 2;
  }

  .mass-evolution__charts {
    grid-template-columns: 1fr;
  }

  .mass-evolution__charts figure + figure {
    border-inline-start: 0;
    border-block-start: 1px solid rgb(100 118 128 / 0.16);
  }

  .mass-evolution__controls {
    display: grid;
    grid-template-columns: auto auto minmax(0, 1fr) auto;
  }

  .mass-evolution__controls output {
    grid-column: 2 / 4;
    min-width: 0;
    text-align: start;
  }
}

@media (prefers-reduced-motion: reduce) {
  .mass-evolution *,
  .mass-evolution *::before,
  .mass-evolution *::after {
    scroll-behavior: auto !important;
    transition-duration: 0.01ms !important;
    animation-duration: 0.01ms !important;
  }
}
</style>
