<script setup lang="ts">
import { computed, ref } from "vue";
import { Plane, Ship } from "lucide-vue-next";
import { t } from "@/i18n/useI18n";
import {
  buildLaunchPosePreview,
  type NedVector,
} from "@/lib/launchPosePreview";
import type { LaunchModeSpec } from "@/types/simulationScenario";

type VectorId = "platform" | "impulse" | "resultant" | "nose";
type ViewId = "perspective" | "plan" | "profile";

const props = defineProps<{
  launchMode: LaunchModeSpec;
  readOnly?: boolean;
}>();

const preview = computed(() => buildLaunchPosePreview(props.launchMode));
const lockedVector = ref<VectorId>("resultant");
const previewVector = ref<VectorId | null>(null);
const activeVector = computed(() => previewVector.value ?? lockedVector.value);
const view = ref<ViewId>("perspective");

const modeIcon = computed(() => (preview.value?.mode === "air" ? Plane : Ship));
const modeLabel = computed(() =>
  t(
    preview.value?.mode === "air"
      ? "launchSiteBody.pose.airEyebrow"
      : "launchSiteBody.pose.shipEyebrow",
  ),
);

const vectorRows = computed(() => {
  const value = preview.value;
  if (!value) return [];
  return [
    {
      id: "platform" as const,
      vector: value.platformVelocityNed,
      label: t("launchSiteBody.pose.platformVelocity"),
      shortLabel: t("launchSiteBody.pose.platformShort"),
      className: "vector-platform",
    },
    {
      id: "impulse" as const,
      vector: value.releaseImpulseNed,
      label: t(
        value.mode === "air"
          ? "launchSiteBody.pose.separationImpulse"
          : "launchSiteBody.pose.ejectImpulse",
      ),
      shortLabel: t(
        value.mode === "air"
          ? "launchSiteBody.pose.separationShort"
          : "launchSiteBody.pose.ejectShort",
      ),
      className: "vector-impulse",
    },
    {
      id: "resultant" as const,
      vector: value.resultantVelocityNed,
      label: t("launchSiteBody.pose.resultantVelocity"),
      shortLabel: t("launchSiteBody.pose.resultantShort"),
      className: "vector-resultant",
    },
    {
      id: "nose" as const,
      vector: value.rocketNoseNed,
      label: t("launchSiteBody.pose.rocketNose"),
      shortLabel: t("launchSiteBody.pose.noseShort"),
      className: "vector-nose",
    },
  ];
});

const selectedRow = computed(
  () =>
    vectorRows.value.find((row) => row.id === activeVector.value) ??
    vectorRows.value[0],
);

const maxVelocityMps = computed(() => {
  const value = preview.value;
  if (!value) return 1;
  return Math.max(
    value.platformSpeedMps,
    value.releaseImpulseMps,
    value.resultantSpeedMps,
    1,
  );
});

function project(vector: NedVector): { x: number; y: number } {
  if (view.value === "plan") return { x: vector.east, y: -vector.north };
  if (view.value === "profile") return { x: vector.north, y: vector.down };
  return {
    x: vector.east * 0.76 + vector.north * 0.48,
    y: vector.down * 0.78 - vector.north * 0.34,
  };
}

function arrowFor(
  id: VectorId,
  vector: NedVector,
): { x: number; y: number; labelX: number; labelY: number } {
  const projected = project(vector);
  const projectedMagnitude = Math.hypot(projected.x, projected.y);
  const physicalMagnitude = Math.hypot(vector.north, vector.east, vector.down);
  const desiredLength =
    id === "nose"
      ? 82
      : physicalMagnitude === 0
        ? 0
        : 24 + (physicalMagnitude / maxVelocityMps.value) * 88;
  const scale = projectedMagnitude > 0 ? desiredLength / projectedMagnitude : 0;
  const x = projected.x * scale;
  const y = projected.y * scale;
  return {
    x,
    y,
    labelX: x + (x >= 0 ? 8 : -8),
    labelY: y + (y >= 0 ? 13 : -8),
  };
}

const arrows = computed(
  () =>
    Object.fromEntries(
      vectorRows.value.map((row) => [row.id, arrowFor(row.id, row.vector)]),
    ) as Record<VectorId, ReturnType<typeof arrowFor>>,
);

const horizonTransform = computed(() => {
  const value = preview.value;
  if (!value) return "";
  const roll = Math.max(-45, Math.min(45, value.platformAttitude.rollDeg));
  const pitchShift = Math.max(
    -26,
    Math.min(26, value.platformAttitude.pitchDeg * 0.8),
  );
  return `translate(260 ${160 + pitchShift}) rotate(${-roll})`;
});

const platformTransform = computed(() => {
  const value = preview.value;
  if (!value) return "";
  if (view.value === "plan") {
    const pitchScale = Math.max(
      0.45,
      Math.abs(Math.cos((value.platformAttitude.pitchDeg * Math.PI) / 180)),
    );
    return `translate(260 160) rotate(${value.platformAttitude.headingDeg}) scale(1 ${pitchScale})`;
  }
  if (view.value === "profile") {
    return `translate(260 160) rotate(${-value.platformAttitude.pitchDeg})`;
  }
  return `translate(260 160) rotate(${value.platformAttitude.headingDeg * 0.35 - value.platformAttitude.rollDeg * 0.55}) skewX(${-value.platformAttitude.pitchDeg * 0.28})`;
});

const headingBugTransform = computed(
  () => `rotate(${preview.value?.platformAttitude.headingDeg ?? 0} 260 160)`,
);

const selectedEquation = computed(() => {
  const value = preview.value;
  if (!value) return "";
  if (activeVector.value === "resultant")
    return t("launchSiteBody.pose.equationResultant");
  if (activeVector.value === "platform") {
    return t(
      value.mode === "air"
        ? "launchSiteBody.pose.equationAirPlatform"
        : "launchSiteBody.pose.equationShipPlatform",
    );
  }
  if (activeVector.value === "impulse") {
    return t(
      value.mode === "air"
        ? "launchSiteBody.pose.equationAirImpulse"
        : "launchSiteBody.pose.equationShipImpulse",
    );
  }
  return t("launchSiteBody.pose.equationNose");
});

const compositionDisclosure = computed(() =>
  t(
    preview.value?.mode === "air"
      ? "launchSiteBody.pose.airComposition"
      : "launchSiteBody.pose.shipComposition",
  ),
);

const accessibleSummary = computed(() => {
  const value = preview.value;
  if (!value) return "";
  return t("launchSiteBody.pose.accessibleSummary", {
    mode: modeLabel.value,
    heading: format(value.platformAttitude.headingDeg, 1),
    pitch: format(value.platformAttitude.pitchDeg, 1),
    roll: format(value.platformAttitude.rollDeg, 1),
    speed: format(value.resultantSpeedMps, 1),
  });
});

const schematicLabel = computed(() => {
  const value = preview.value;
  if (!value) return "";
  return t("launchSiteBody.pose.schematicAria", {
    mode: modeLabel.value,
    heading: format(value.platformAttitude.headingDeg, 1),
  });
});

function format(value: number, digits = 1): string {
  return Number.isFinite(value) ? value.toFixed(digits) : (0).toFixed(digits);
}

function selectVector(id: VectorId): void {
  lockedVector.value = id;
  previewVector.value = null;
}
</script>

<template>
  <section
    v-if="preview"
    class="pose-director"
    data-testid="launch-platform-pose-visualizer"
    :data-mode="preview.mode"
    aria-labelledby="launch-pose-title"
  >
    <header class="pose-header">
      <div class="pose-identity">
        <span class="pose-icon" aria-hidden="true">
          <component :is="modeIcon" :size="18" :stroke-width="1.6" />
        </span>
        <div>
          <p class="pose-eyebrow">{{ modeLabel }}</p>
          <h3 id="launch-pose-title" class="pose-title">
            {{ t("launchSiteBody.pose.title") }}
          </h3>
        </div>
      </div>
      <div class="pose-source">
        <span class="pose-source__dot" aria-hidden="true" />
        {{ t("launchSiteBody.pose.source") }}
      </div>
    </header>

    <p
      class="sr-only"
      role="status"
      aria-live="polite"
      data-testid="launch-pose-live-summary"
    >
      {{ accessibleSummary }}
    </p>

    <div class="pose-layout">
      <div class="pose-stage-wrap">
        <div
          class="view-switch"
          :aria-label="t('launchSiteBody.pose.viewLabel')"
        >
          <button
            v-for="viewId in ['perspective', 'plan', 'profile'] as ViewId[]"
            :key="viewId"
            type="button"
            :aria-pressed="view === viewId"
            :data-testid="`launch-pose-view-${viewId}`"
            @click="view = viewId"
          >
            {{ t(`launchSiteBody.pose.views.${viewId}`) }}
          </button>
        </div>

        <div class="pose-stage" dir="ltr">
          <svg
            viewBox="0 0 520 320"
            role="img"
            :aria-label="schematicLabel"
            data-testid="launch-pose-schematic"
          >
            <defs>
              <pattern
                id="pose-grid"
                width="26"
                height="26"
                patternUnits="userSpaceOnUse"
              >
                <path d="M26 0H0V26" class="grid-line" />
              </pattern>
              <marker
                id="arrow-platform"
                markerWidth="8"
                markerHeight="8"
                refX="7"
                refY="4"
                orient="auto"
              >
                <path d="M0 0L8 4L0 8Z" class="head-platform" />
              </marker>
              <marker
                id="arrow-impulse"
                markerWidth="8"
                markerHeight="8"
                refX="7"
                refY="4"
                orient="auto"
              >
                <path d="M0 0L8 4L0 8Z" class="head-impulse" />
              </marker>
              <marker
                id="arrow-resultant"
                markerWidth="8"
                markerHeight="8"
                refX="7"
                refY="4"
                orient="auto"
              >
                <path d="M0 0L8 4L0 8Z" class="head-resultant" />
              </marker>
              <marker
                id="arrow-nose"
                markerWidth="8"
                markerHeight="8"
                refX="7"
                refY="4"
                orient="auto"
              >
                <path d="M0 0L8 4L0 8Z" class="head-nose" />
              </marker>
              <filter
                id="selected-glow"
                x="-60%"
                y="-60%"
                width="220%"
                height="220%"
              >
                <feGaussianBlur stdDeviation="3" result="blur" />
                <feMerge>
                  <feMergeNode in="blur" />
                  <feMergeNode in="SourceGraphic" />
                </feMerge>
              </filter>
            </defs>

            <rect width="520" height="320" class="stage-base" />
            <rect width="520" height="320" fill="url(#pose-grid)" />

            <g class="compass">
              <circle cx="260" cy="160" r="128" />
              <circle cx="260" cy="160" r="115" class="compass-inner" />
              <path d="M260 25V42 M395 160H378 M260 295V278 M125 160H142" />
              <text x="260" y="18" text-anchor="middle">N</text>
              <text x="407" y="164" text-anchor="middle">E</text>
              <text x="260" y="311" text-anchor="middle">S</text>
              <text x="113" y="164" text-anchor="middle">W</text>
              <g :transform="headingBugTransform" class="heading-bug">
                <path d="M260 27L254 39H266Z" />
              </g>
            </g>

            <g :transform="horizonTransform" class="horizon-plane">
              <path d="M105 0H415" />
              <path d="M180 -5V5 M220 -3V3 M300 -3V3 M340 -5V5" />
            </g>

            <g :transform="platformTransform" class="platform-silhouette">
              <template v-if="preview.mode === 'air'">
                <path
                  d="M0 -34L7 -6L50 5L51 12L8 8L5 31L16 39L15 44L0 36L-15 44L-16 39L-5 31L-8 8L-51 12L-50 5L-7 -6Z"
                />
                <path d="M-31 9H31" class="silhouette-detail" />
              </template>
              <template v-else>
                <path d="M0 -43L20 -19L25 29L15 42H-15L-25 29L-20 -19Z" />
                <path
                  d="M-18 -7H18 M-20 10H20 M-17 27H17"
                  class="silhouette-detail"
                />
                <rect
                  x="-8"
                  y="-17"
                  width="16"
                  height="19"
                  class="ship-bridge"
                />
              </template>
              <circle cx="0" cy="0" r="4" class="datum-node" />
            </g>

            <g class="vectors">
              <g
                v-for="row in vectorRows"
                :key="row.id"
                :class="[
                  row.className,
                  { 'is-selected': activeVector === row.id },
                ]"
                :data-testid="`launch-pose-arrow-${row.id}`"
              >
                <line
                  x1="260"
                  y1="160"
                  :x2="260 + arrows[row.id].x"
                  :y2="160 + arrows[row.id].y"
                  :marker-end="`url(#arrow-${row.id})`"
                />
                <text
                  :x="260 + arrows[row.id].labelX"
                  :y="160 + arrows[row.id].labelY"
                  :text-anchor="arrows[row.id].x < 0 ? 'end' : 'start'"
                >
                  {{ row.shortLabel }}
                </text>
              </g>
            </g>

            <g class="axis-key">
              <path d="M28 269V234 M28 269H63" />
              <text x="25" y="226">N</text>
              <text x="68" y="273">E</text>
              <text x="28" y="288">D+</text>
            </g>
            <text x="24" y="24" class="heading-readout">
              HDG {{ format(preview.platformAttitude.headingDeg, 1) }}°
            </text>
          </svg>
        </div>
      </div>

      <aside class="pose-controls">
        <div
          class="vector-legend"
          :aria-label="t('launchSiteBody.pose.vectorLegend')"
        >
          <button
            v-for="row in vectorRows"
            :key="row.id"
            type="button"
            :class="[row.className, { 'is-selected': activeVector === row.id }]"
            :aria-pressed="lockedVector === row.id"
            :data-testid="`launch-pose-vector-${row.id}`"
            @mouseenter="previewVector = row.id"
            @mouseleave="previewVector = null"
            @focus="previewVector = row.id"
            @blur="previewVector = null"
            @click="selectVector(row.id)"
          >
            <span class="legend-swatch" aria-hidden="true" />
            <span class="legend-copy">
              <span>{{ row.label }}</span>
              <small v-if="row.id !== 'nose'">
                {{
                  format(
                    Math.hypot(
                      row.vector.north,
                      row.vector.east,
                      row.vector.down,
                    ),
                    1,
                  )
                }}
                m/s
              </small>
              <small v-else>{{ t("launchSiteBody.pose.attitudeCue") }}</small>
            </span>
          </button>
        </div>

        <div class="vector-detail" data-testid="launch-pose-vector-detail">
          <div class="detail-heading">
            <span>{{ selectedRow?.label }}</span>
            <span>NED</span>
          </div>
          <dl dir="ltr">
            <div>
              <dt>N</dt>
              <dd>{{ format(selectedRow?.vector.north ?? 0, 2) }}</dd>
            </div>
            <div>
              <dt>E</dt>
              <dd>{{ format(selectedRow?.vector.east ?? 0, 2) }}</dd>
            </div>
            <div>
              <dt>D</dt>
              <dd>{{ format(selectedRow?.vector.down ?? 0, 2) }}</dd>
            </div>
          </dl>
          <p>{{ selectedEquation }}</p>
        </div>
      </aside>
    </div>

    <dl class="pose-readouts" dir="ltr">
      <div>
        <dt>{{ t("launchSiteBody.pose.heading") }}</dt>
        <dd>{{ format(preview.platformAttitude.headingDeg) }}°</dd>
      </div>
      <div>
        <dt>{{ t("launchSiteBody.pose.pitch") }}</dt>
        <dd>{{ format(preview.platformAttitude.pitchDeg) }}°</dd>
      </div>
      <div>
        <dt>{{ t("launchSiteBody.pose.roll") }}</dt>
        <dd>{{ format(preview.platformAttitude.rollDeg) }}°</dd>
      </div>
      <div>
        <dt>{{ t("launchSiteBody.pose.platformSpeed") }}</dt>
        <dd>{{ format(preview.platformSpeedMps) }} m/s</dd>
      </div>
      <div class="resultant-readout">
        <dt>{{ t("launchSiteBody.pose.resultantSpeed") }}</dt>
        <dd>{{ format(preview.resultantSpeedMps) }} m/s</dd>
      </div>
    </dl>

    <div class="pose-disclosures">
      <p class="composition-note">{{ compositionDisclosure }}</p>
      <p class="truth-note">{{ t("launchSiteBody.pose.truthDisclosure") }}</p>
      <p class="board-note" data-testid="launch-pose-board-disclosure">
        {{ t("launchSiteBody.pose.boardDisclosure") }}
      </p>
    </div>
  </section>
</template>

<style scoped>
.pose-director {
  --pose-cyan: #54c9e8;
  --pose-amber: #f0ad4e;
  --pose-bone: #f2efe4;
  --pose-muted: #87939f;
  min-width: 0;
  overflow: hidden;
  border: 1px solid
    color-mix(in srgb, var(--color-line, #303843) 84%, transparent);
  border-radius: 0.5rem;
  background: #080c10;
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.04),
    0 14px 36px rgba(0, 0, 0, 0.24);
}

.pose-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 1rem;
  padding: 0.9rem 1rem 0.8rem;
  border-bottom: 1px solid rgba(84, 201, 232, 0.14);
}

.pose-identity {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 0.7rem;
}
.pose-icon {
  display: grid;
  width: 2.25rem;
  height: 2.25rem;
  flex: none;
  place-items: center;
  border: 1px solid rgba(84, 201, 232, 0.34);
  color: var(--pose-cyan);
  background: rgba(84, 201, 232, 0.055);
}
.pose-eyebrow,
.pose-source,
.view-switch,
.vector-legend,
.vector-detail,
.pose-readouts {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}
.pose-eyebrow {
  color: var(--pose-cyan);
  font-size: 0.625rem;
  letter-spacing: 0.14em;
  text-transform: uppercase;
}
.pose-title {
  margin-top: 0.18rem;
  color: var(--color-text-primary, #edf3f7);
  font-family: var(--font-display, inherit);
  font-size: 1rem;
  font-weight: 500;
}
.pose-source {
  display: flex;
  max-width: 16rem;
  align-items: center;
  gap: 0.4rem;
  color: var(--pose-muted);
  font-size: 0.625rem;
  line-height: 1.45;
  text-align: end;
}
.pose-source__dot {
  width: 0.38rem;
  height: 0.38rem;
  flex: none;
  border: 1px solid var(--pose-cyan);
  transform: rotate(45deg);
}

.pose-layout {
  display: grid;
  min-width: 0;
  grid-template-columns: minmax(0, 1.55fr) minmax(12.5rem, 0.72fr);
}
.pose-stage-wrap {
  min-width: 0;
  border-inline-end: 1px solid rgba(84, 201, 232, 0.12);
}
.view-switch {
  display: flex;
  gap: 0.15rem;
  padding: 0.5rem 0.65rem 0;
}
.view-switch button {
  border: 1px solid transparent;
  padding: 0.28rem 0.45rem;
  color: var(--pose-muted);
  font-size: 0.58rem;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  transition: 140ms ease;
}
.view-switch button:hover,
.view-switch button[aria-pressed="true"] {
  border-color: rgba(84, 201, 232, 0.38);
  color: var(--pose-cyan);
  background: rgba(84, 201, 232, 0.06);
}
.view-switch button:focus-visible,
.vector-legend button:focus-visible {
  outline: 2px solid var(--pose-cyan);
  outline-offset: 2px;
}
.pose-stage {
  min-width: 0;
  padding: 0.25rem 0.4rem 0.6rem;
}
.pose-stage svg {
  display: block;
  width: 100%;
  min-width: 0;
  height: auto;
  max-height: 25rem;
}
.stage-base {
  fill: #05090d;
}
.grid-line {
  fill: none;
  stroke: rgba(84, 201, 232, 0.075);
  stroke-width: 0.7;
}
.compass circle,
.compass path {
  fill: none;
  stroke: rgba(84, 201, 232, 0.28);
  stroke-width: 1;
}
.compass .compass-inner {
  stroke-dasharray: 2 8;
}
.compass text,
.axis-key text,
.heading-readout,
.vectors text {
  fill: #81919e;
  font:
    9px ui-monospace,
    monospace;
  letter-spacing: 0.08em;
}
.heading-bug path {
  fill: var(--pose-cyan);
  stroke: none;
}
.horizon-plane path {
  fill: none;
  stroke: rgba(84, 201, 232, 0.22);
  stroke-width: 1;
  stroke-dasharray: 4 5;
}
.platform-silhouette {
  transition: transform 180ms ease;
}
.platform-silhouette > path,
.platform-silhouette > rect {
  fill: rgba(84, 201, 232, 0.08);
  stroke: #bbd3dc;
  stroke-width: 1.25;
  vector-effect: non-scaling-stroke;
}
.platform-silhouette .silhouette-detail {
  fill: none;
  stroke: rgba(187, 211, 220, 0.5);
}
.platform-silhouette .ship-bridge {
  fill: rgba(240, 173, 78, 0.12);
}
.platform-silhouette .datum-node {
  fill: #05090d;
  stroke: var(--pose-cyan);
}
.axis-key path {
  fill: none;
  stroke: rgba(84, 201, 232, 0.45);
}

.vectors line {
  opacity: 0.46;
  stroke-width: 2;
  vector-effect: non-scaling-stroke;
  transition:
    opacity 140ms ease,
    stroke-width 140ms ease;
}
.vectors text {
  opacity: 0.7;
  transition: opacity 140ms ease;
}
.vectors .is-selected line {
  opacity: 1;
  stroke-width: 3;
  filter: url(#selected-glow);
}
.vectors .is-selected text {
  opacity: 1;
}
.vector-platform line,
.vector-platform .legend-swatch {
  stroke: var(--pose-cyan);
  background: var(--pose-cyan);
}
.head-platform {
  fill: var(--pose-cyan);
}
.vector-impulse line,
.vector-impulse .legend-swatch {
  stroke: var(--pose-amber);
  background: var(--pose-amber);
}
.head-impulse {
  fill: var(--pose-amber);
}
.vector-resultant line,
.vector-resultant .legend-swatch {
  stroke: var(--pose-bone);
  background: var(--pose-bone);
}
.head-resultant {
  fill: var(--pose-bone);
}
.vector-nose line {
  stroke: var(--pose-bone);
  stroke-dasharray: 4 4;
}
.vector-nose .legend-swatch {
  border: 1px dashed var(--pose-bone);
  background: transparent;
}
.head-nose {
  fill: var(--pose-bone);
}

.pose-controls {
  min-width: 0;
  padding: 0.75rem;
  background: rgba(12, 17, 22, 0.72);
}
.vector-legend {
  display: grid;
  gap: 0.3rem;
}
.vector-legend button {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 0.6rem;
  border: 1px solid transparent;
  padding: 0.48rem 0.5rem;
  color: #aab5bd;
  text-align: start;
  transition: 140ms ease;
}
.vector-legend button:hover,
.vector-legend button.is-selected {
  border-color: rgba(255, 255, 255, 0.12);
  background: rgba(255, 255, 255, 0.035);
  color: #f0f5f7;
}
.legend-swatch {
  width: 1.7rem;
  height: 2px;
  flex: none;
}
.legend-copy {
  display: flex;
  min-width: 0;
  flex: 1;
  justify-content: space-between;
  gap: 0.5rem;
  font-size: 0.625rem;
  line-height: 1.35;
}
.legend-copy small {
  flex: none;
  color: #788692;
  font-size: 0.58rem;
}
.vector-detail {
  margin-top: 0.75rem;
  border-top: 1px solid rgba(84, 201, 232, 0.13);
  padding-top: 0.7rem;
}
.detail-heading {
  display: flex;
  justify-content: space-between;
  gap: 0.5rem;
  color: #dce5e9;
  font-size: 0.625rem;
}
.detail-heading span:last-child {
  color: var(--pose-cyan);
  letter-spacing: 0.12em;
}
.vector-detail dl {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 0.3rem;
  margin-top: 0.55rem;
}
.vector-detail dl div {
  border-inline-start: 1px solid rgba(84, 201, 232, 0.22);
  padding-inline-start: 0.38rem;
}
.vector-detail dt {
  color: #70808c;
  font-size: 0.55rem;
}
.vector-detail dd {
  margin-top: 0.1rem;
  color: #e8eff2;
  font-size: 0.72rem;
  font-variant-numeric: tabular-nums;
}
.vector-detail p {
  margin-top: 0.65rem;
  color: #7f8d97;
  font-size: 0.6rem;
  line-height: 1.55;
}

.pose-readouts {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  border-top: 1px solid rgba(84, 201, 232, 0.13);
  border-bottom: 1px solid rgba(84, 201, 232, 0.13);
}
.pose-readouts > div {
  min-width: 0;
  padding: 0.65rem 0.75rem;
  border-inline-end: 1px solid rgba(84, 201, 232, 0.1);
}
.pose-readouts > div:last-child {
  border-inline-end: 0;
}
.pose-readouts dt {
  color: #70808c;
  font-size: 0.55rem;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}
.pose-readouts dd {
  margin-top: 0.2rem;
  color: #dce6ea;
  font-size: 0.75rem;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.pose-readouts .resultant-readout dd {
  color: var(--pose-bone);
  font-weight: 600;
}
.pose-disclosures {
  display: grid;
  gap: 0.45rem;
  padding: 0.75rem 1rem 0.9rem;
  font-size: 0.6875rem;
  line-height: 1.55;
}
.composition-note {
  color: #a9b4bc;
}
.truth-note {
  color: #768690;
}
.board-note {
  border-inline-start: 2px solid var(--pose-amber);
  padding-inline-start: 0.65rem;
  color: #d8aa64;
}

@media (max-width: 760px) {
  .pose-layout {
    grid-template-columns: 1fr;
  }
  .pose-stage-wrap {
    border-inline-end: 0;
    border-bottom: 1px solid rgba(84, 201, 232, 0.12);
  }
  .vector-legend {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .pose-readouts {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
  .pose-readouts > div:nth-child(3) {
    border-inline-end: 0;
  }
  .pose-readouts > div:nth-child(n + 4) {
    border-top: 1px solid rgba(84, 201, 232, 0.1);
  }
  .pose-readouts .resultant-readout {
    grid-column: span 2;
  }
}

@media (max-width: 440px) {
  .pose-header {
    flex-direction: column;
    gap: 0.55rem;
    padding: 0.8rem;
  }
  .pose-source {
    max-width: none;
    text-align: start;
  }
  .pose-stage {
    padding-inline: 0;
  }
  .pose-stage svg {
    min-height: 14.5rem;
  }
  .view-switch {
    overflow-x: auto;
    padding-inline: 0.5rem;
  }
  .view-switch button {
    min-height: 2rem;
    font-size: 0.625rem;
  }
  .pose-controls {
    padding: 0.65rem;
  }
  .vector-legend {
    grid-template-columns: 1fr;
  }
  .legend-copy {
    font-size: 0.6875rem;
  }
  .legend-copy small {
    font-size: 0.625rem;
  }
  .vector-detail p,
  .pose-source {
    font-size: 0.6875rem;
  }
  .pose-readouts {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .pose-readouts > div,
  .pose-readouts > div:nth-child(3) {
    border-inline-end: 1px solid rgba(84, 201, 232, 0.1);
    border-top: 1px solid rgba(84, 201, 232, 0.1);
    padding: 0.58rem;
  }
  .pose-readouts > div:nth-child(odd) {
    border-inline-start: 0;
  }
  .pose-readouts > div:nth-child(even) {
    border-inline-end: 0;
  }
  .pose-readouts .resultant-readout {
    grid-column: 1 / -1;
    border-inline-end: 0;
  }
  .pose-readouts dt {
    font-size: 0.625rem;
  }
  .pose-readouts dd {
    font-size: 0.75rem;
  }
  .pose-disclosures {
    padding-inline: 0.8rem;
    font-size: 0.6875rem;
  }
}

@media (prefers-reduced-motion: reduce) {
  .platform-silhouette,
  .vectors line,
  .vectors text,
  .view-switch button,
  .vector-legend button {
    transition: none;
  }
}
</style>
