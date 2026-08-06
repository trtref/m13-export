<script setup lang="ts">
/**
 * AttitudeHorizon — 2D artificial horizon (ADI) for the live GCS view.
 *
 * Replaces the prior `CinemaPane` (3D Three.js rocket model) per operator
 * feedback (J-GCS.LIVE-HORIZON, 2026-06-05): in a real ground control
 * station the operator needs an *instrument*, not a cinematic 3D scene.
 * A 2D pitch ball + roll arc is the standard cockpit Attitude Direction
 * Indicator (ADI) and reads faster than rotating a model under low-FPS
 * telemetry (~5 Hz).
 *
 * Rule cross-references:
 *   * Rule #36 (Output Provenance) — every readout traces to the live
 *     `TelemetryFrame.{pitch,roll,yaw}` passed as the `frame` prop. When
 *     `frame` is null we render an explicit "no telemetry" state instead
 *     of a fabricated horizontal attitude.
 *   * Rule #23 (Reusability) — prop-based shape mirrors the sibling
 *     `<HudOverlay :frame=…>` (`web/src/components/perceptual/HudOverlay.vue`).
 *     Same wire contract, so a future post-flight scrubber can feed the
 *     same frame stream without store coupling.
 *   * Rule #25 (Self-Documenting) — every scalar carries unit suffix and
 *     every named constant carries the physical meaning + citation.
 *
 * Conventions used (matching JIHAD telemetry contract in `api/gcs.ts`):
 *   * `pitch_deg`  ∈ [-90, +90]   0 = horizontal, +90 = nose vertical up
 *                                 (rocket launch convention, not aviation 0=horizon)
 *   * `roll_deg`   ∈ [-180, +180] positive = right-wing-down (standard ADI)
 *   * `yaw_deg`    ∈ [0, 360)      0 = north, 90 = east (true heading)
 *
 * ADI display rules:
 *   * The horizon LINE moves DOWN as the rocket pitches UP (the world
 *     drops out of view). Pitch ladder ticks visible every 10°.
 *   * The horizon ROTATES OPPOSITE to roll (rocket rolls right → world
 *     appears to tilt left as seen from the rocket's frame).
 *   * The aircraft symbol stays fixed at viewport center.
 *
 * @req SR-UX-070
 */
import { computed } from "vue";
import type { TelemetryFrame } from "@/api/gcs";
import { useI18n } from "@/i18n/useI18n";

const { t } = useI18n();

const props = defineProps<{
  frame: TelemetryFrame | null;
}>();

// ── Convention constants (Rule #25 — named + cited) ─────────────────────────

// SVG viewBox: 200 wide × 120 tall, origin at center. Aspect 5:3 matches
// the parent's aspect-[16/10] container with letterboxing absorbed by
// the outer aspect wrapper.
const VB_W_PX = 200;
const VB_H_PX = 120;

// Pitch-to-pixel scale: 2 px per degree means ±60° fits within the
// inner viewport, while ±90° pushes the horizon fully off-screen
// (all-sky or all-earth). Calibrated so a 10° pitch change is a clearly
// readable ~20 px shift at typical display sizes.
const PITCH_PX_PER_DEG = 2;

// Pitch ladder ticks: every 10°, labelled at multiples of 30°.
const PITCH_TICK_STEP_DEG = 10;
const PITCH_LABEL_STEP_DEG = 30;
const PITCH_TICK_RANGE_DEG = 90; // render ladder from -90 to +90 (full envelope)

// Roll arc markers (standard ADI): 0, ±10, ±20, ±30, ±45, ±60, ±90.
const ROLL_ARC_MARKERS_DEG = [
  -90, -60, -45, -30, -20, -10, 0, 10, 20, 30, 45, 60, 90,
];
const ROLL_ARC_MAJOR_DEG = new Set([-90, -60, -30, 0, 30, 60, 90]);

// Color palette (matches the JIHAD design tokens used elsewhere in GCS).
const SKY_COLOR = "#3a78a3"; // cockpit-style sky blue
const EARTH_COLOR = "#7a5a3a"; // tan-brown ground
const HORIZON_COLOR = "#f5f5f0"; // bright bone-white horizon line
const TICK_COLOR = "#f5f5f0";
const AIRCRAFT_COLOR = "#f4c443"; // amber aircraft symbol (standard ADI)
const ROLL_POINTER_COLOR = "#f4c443";
const NO_DATA_COLOR = "#2a2c30"; // muted graphite for the no-telemetry state
const TEXT_COLOR = "#e8e8e2";

// ── Computed (reactive on every frame change) ───────────────────────────────

const hasTelemetry = computed<boolean>(
  () =>
    typeof props.frame?.pitch === "number" &&
    Number.isFinite(props.frame.pitch) &&
    typeof props.frame?.roll === "number" &&
    Number.isFinite(props.frame.roll) &&
    typeof props.frame?.yaw === "number" &&
    Number.isFinite(props.frame.yaw),
);

const pitchDeg = computed<number>(() => props.frame?.pitch ?? 0);
const rollDeg = computed<number>(() => props.frame?.roll ?? 0);
const yawDeg = computed<number>(() => props.frame?.yaw ?? 0);

// SVG transform for the rotating horizon group.
//
// Order matters:
//   1. rotate(-roll_deg) around the center (roll axis in the rocket frame
//      is +ve right-wing-down; the world rotates the opposite direction
//      from the cockpit's POV, hence the negation).
//   2. translate(0, +pitch_px) shifts the horizon downward as the nose
//      pitches up (SVG +y is downward).
const horizonTransform = computed<string>(() => {
  if (!hasTelemetry.value) return "rotate(0)";
  const pitchPx = pitchDeg.value * PITCH_PX_PER_DEG;
  return `rotate(${-rollDeg.value}) translate(0 ${pitchPx})`;
});

// Roll pointer rotation (mirrors the horizon's roll component but
// stays at the top of the dial, not translated by pitch).
const rollPointerTransform = computed<string>(() => {
  if (!hasTelemetry.value) return "rotate(0)";
  return `rotate(${-rollDeg.value})`;
});

// Heading readout — 3-digit zero-padded format (000-359).
const headingText = computed<string>(() => {
  if (!hasTelemetry.value) return "---";
  // Wrap to [0, 360) explicitly to defend against telemetry that may
  // overshoot during rapid yaw rates.
  const wrapped = ((yawDeg.value % 360) + 360) % 360;
  return String(Math.round(wrapped)).padStart(3, "0");
});

// Cardinal letter from current heading — for quick orientation glance.
function cardinalFor(headingDeg: number): string {
  const wrapped = ((headingDeg % 360) + 360) % 360;
  // 8-point compass: N, NE, E, SE, S, SW, W, NW
  const idx = Math.round(wrapped / 45) % 8;
  return ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][idx] ?? "N";
}
const cardinalLabel = computed<string>(() => {
  if (!hasTelemetry.value) return "—";
  return cardinalFor(yawDeg.value);
});

// Pitch ladder tick positions (memoized — these never change).
interface PitchTick {
  y: number;
  deg: number;
  isLabel: boolean;
}
const pitchTicks = computed<PitchTick[]>(() => {
  const ticks: PitchTick[] = [];
  for (
    let d = -PITCH_TICK_RANGE_DEG;
    d <= PITCH_TICK_RANGE_DEG;
    d += PITCH_TICK_STEP_DEG
  ) {
    if (d === 0) continue; // horizon line drawn separately
    ticks.push({
      y: -d * PITCH_PX_PER_DEG,  // negative because pitch up = horizon down = ticks above center go to negative pitch
      deg: d,
      isLabel: d % PITCH_LABEL_STEP_DEG === 0,
    });
  }
  return ticks;
});

// Pitch readout — sign + 2-digit (e.g. "+87°", "-12°"). Always with sign.
const pitchText = computed<string>(() => {
  if (!hasTelemetry.value) return "---";
  const v = Math.round(pitchDeg.value);
  const sign = v >= 0 ? "+" : "";
  return `${sign}${v}°`;
});

const rollText = computed<string>(() => {
  if (!hasTelemetry.value) return "---";
  const v = Math.round(rollDeg.value);
  const sign = v >= 0 ? "+" : "";
  return `${sign}${v}°`;
});

// Pre-computed roll arc tick paths (positioned around a 90 px radius arc
// at the top of the dial).
const ROLL_ARC_RADIUS_PX = 50;
interface RollMarker {
  angle: number;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  isMajor: boolean;
  labelX?: number;
  labelY?: number;
  label?: string;
}
const rollMarkers = computed<RollMarker[]>(() =>
  ROLL_ARC_MARKERS_DEG.map((deg) => {
  // Map roll angle to position on top semicircle. 0° = directly above center.
  // Using -90° baseline so 0° roll points straight up.
    const angleRad = ((deg - 90) * Math.PI) / 180;
    const isMajor = ROLL_ARC_MAJOR_DEG.has(deg);
    const innerR = isMajor ? ROLL_ARC_RADIUS_PX - 6 : ROLL_ARC_RADIUS_PX - 3;
    const outerR = ROLL_ARC_RADIUS_PX;
    const labelR = ROLL_ARC_RADIUS_PX - 12;
  return {
    angle: deg,
    x1: innerR * Math.cos(angleRad),
    y1: innerR * Math.sin(angleRad),
    x2: outerR * Math.cos(angleRad),
    y2: outerR * Math.sin(angleRad),
    isMajor,
    labelX: isMajor && deg !== 0 ? labelR * Math.cos(angleRad) : undefined,
    labelY: isMajor && deg !== 0 ? labelR * Math.sin(angleRad) : undefined,
    label: isMajor && deg !== 0 ? String(Math.abs(deg)) : undefined,
    };
  }),
);
</script>

<template>
  <div
    class="relative aspect-[16/10] w-full overflow-hidden rounded-lg border border-line bg-graphite-deeper/40"
    data-testid="attitude-horizon"
    :data-has-telemetry="hasTelemetry"
    role="img"
    :aria-label="t('attitudeHorizon.aria')"
  >
    <svg
      :viewBox="`${-VB_W_PX / 2} ${-VB_H_PX / 2} ${VB_W_PX} ${VB_H_PX}`"
      preserveAspectRatio="xMidYMid meet"
      class="block h-full w-full"
      :aria-hidden="!hasTelemetry"
    >
      <!--
        Clip path keeps the rotating horizon inside a circular dial — the
        classical ADI shape. Without this, the rotated sky/earth rectangles
        would bleed into the roll arc and corners.
      -->
      <defs>
        <clipPath id="attHorizonDial">
          <circle cx="0" cy="0" r="48" />
        </clipPath>
      </defs>

      <!-- Outer dial bezel -->
      <circle
        cx="0"
        cy="0"
        r="48"
        fill="#1a1c20"
        stroke="#3a3c40"
        stroke-width="0.8"
      />

      <!-- Sky/earth + horizon + pitch ladder (clipped to dial circle) -->
      <g clip-path="url(#attHorizonDial)">
        <template v-if="hasTelemetry">
          <g :transform="horizonTransform">
            <!-- Sky (large enough to cover the dial at any rotation/translation) -->
            <rect
              x="-200"
              y="-400"
              width="400"
              height="400"
              :fill="SKY_COLOR"
            />
            <!-- Earth -->
            <rect x="-200" y="0" width="400" height="400" :fill="EARTH_COLOR" />
            <!-- Horizon line -->
            <line
              x1="-200"
              y1="0"
              x2="200"
              y2="0"
              :stroke="HORIZON_COLOR"
              stroke-width="1.2"
            />

            <!-- Pitch ladder ticks -->
            <g
              :stroke="TICK_COLOR"
              stroke-width="0.6"
              :fill="TICK_COLOR"
              font-size="6"
              font-family="ui-monospace, monospace"
              text-anchor="middle"
            >
              <g v-for="tick in pitchTicks" :key="tick.deg">
                <!-- Tick mark: wider for labelled (multiples of 30°), narrower otherwise -->
                <line
                  :x1="tick.isLabel ? -18 : -8"
                  :y1="tick.y"
                  :x2="tick.isLabel ? 18 : 8"
                  :y2="tick.y"
                />
                <!-- Pitch labels (left + right of the tick) -->
                <template v-if="tick.isLabel">
                  <text :x="-24" :y="tick.y + 2" text-anchor="end">
                    {{ Math.abs(tick.deg) }}
                  </text>
                  <text :x="24" :y="tick.y + 2" text-anchor="start">
                    {{ Math.abs(tick.deg) }}
                  </text>
                </template>
              </g>
            </g>
          </g>
        </template>
        <!-- No-telemetry state: flat grey + diagonal stripe to signal "no signal" -->
        <template v-else>
          <rect
            x="-50"
            y="-50"
            width="100"
            height="100"
            :fill="NO_DATA_COLOR"
          />
          <line
            x1="-35"
            y1="-35"
            x2="35"
            y2="35"
            stroke="#3a3c40"
            stroke-width="1.2"
            stroke-dasharray="3 3"
          />
          <line
            x1="-35"
            y1="35"
            x2="35"
            y2="-35"
            stroke="#3a3c40"
            stroke-width="1.2"
            stroke-dasharray="3 3"
          />
        </template>
      </g>

      <!-- Roll arc (always visible — fixed dial decoration) -->
      <g
        :stroke="TEXT_COLOR"
        stroke-width="0.6"
        :fill="TEXT_COLOR"
        font-size="5"
        font-family="ui-monospace, monospace"
        text-anchor="middle"
      >
        <!-- Arc path: top half-circle from -90° to +90° at radius 50 -->
        <path
          d="M -50 0 A 50 50 0 0 1 50 0"
          fill="none"
          :stroke="TEXT_COLOR"
          stroke-width="0.4"
          opacity="0.4"
        />
        <g v-for="m in rollMarkers" :key="m.angle">
          <line
            :x1="m.x1"
            :y1="m.y1"
            :x2="m.x2"
            :y2="m.y2"
            :stroke-width="m.isMajor ? 1 : 0.5"
          />
          <text v-if="m.label" :x="m.labelX" :y="(m.labelY ?? 0) + 1.5">
            {{ m.label }}
          </text>
        </g>
        <!-- Roll pointer (yellow triangle anchored at top of arc, rotates with roll) -->
        <g :transform="rollPointerTransform">
          <polygon
            points="0,-56 -3,-50 3,-50"
            :fill="ROLL_POINTER_COLOR"
            :stroke="ROLL_POINTER_COLOR"
            stroke-width="0.4"
          />
        </g>
      </g>

      <!-- Aircraft symbol (fixed at center, never rotates) -->
      <g
        :fill="AIRCRAFT_COLOR"
        :stroke="AIRCRAFT_COLOR"
        stroke-width="1.4"
        stroke-linecap="round"
      >
        <!-- Center dot -->
        <circle cx="0" cy="0" r="1.2" />
        <!-- Left wing -->
        <line x1="-18" y1="0" x2="-6" y2="0" />
        <!-- Right wing -->
        <line x1="6" y1="0" x2="18" y2="0" />
        <!-- Tail/down marker -->
        <line x1="0" y1="0" x2="0" y2="4" />
      </g>

      <!-- Heading tape at bottom of viewBox -->
      <g
        :fill="TEXT_COLOR"
        font-family="ui-monospace, monospace"
        text-anchor="middle"
      >
        <rect
          x="-30"
          y="52"
          width="60"
          height="8"
          fill="#1a1c20"
          stroke="#3a3c40"
          stroke-width="0.4"
          rx="1"
        />
        <text x="0" y="58" font-size="6">
          HDG {{ headingText }}° · {{ cardinalLabel }}
        </text>
      </g>
    </svg>

    <!-- Numeric status pills (top-left) — operator gets a redundant
         numeric readout in addition to the visual indicators. Always
         tabular-nums so the digits don't shimmer when values update. -->
    <div
      class="pointer-events-none absolute left-3 top-3 flex flex-col gap-1.5"
    >
      <div
        class="rounded-full bg-graphite-deeper/85 px-3 py-1 text-2xs text-text-secondary"
      >
        attitude · live
      </div>
      <div
        v-if="hasTelemetry"
        class="rounded-full bg-graphite-deeper/85 px-3 py-1 font-mono text-3xs tabular-nums text-text-muted"
        data-testid="attitude-horizon-pills"
      >
        P {{ pitchText }} · R {{ rollText }} · H {{ headingText }}°
      </div>
      <div
        v-else
        class="rounded-full bg-warning/[0.10] border border-warning/30 px-3 py-1 font-mono text-3xs tabular-nums text-warning"
        data-testid="attitude-horizon-no-data"
      >
        no telemetry
      </div>
    </div>
  </div>
</template>
