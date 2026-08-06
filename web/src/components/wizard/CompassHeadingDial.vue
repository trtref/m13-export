<script setup lang="ts">
/**
 * Read-only compass feedback for an authored heading.
 *
 * The parent remains the only owner of the value and the only editable
 * surface. This component defensively normalises its finite numeric prop for
 * display, then rotates clockwise from North (0 deg) in the SVG screen frame.
 */
import { computed, ref, watch } from "vue";

const props = withDefaults(
  defineProps<{
    headingDeg: number;
    label?: string;
  }>(),
  {
    label: "Compass",
  },
);

const normalizedHeadingDeg = computed<number>(() => {
  if (!Number.isFinite(props.headingDeg)) return 0;
  return ((props.headingDeg % 360) + 360) % 360;
});

const cardinalDirection = computed<string>(() => {
  const index = Math.round(normalizedHeadingDeg.value / 45) % 8;
  return ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][index] ?? "N";
});

const headingText = computed<string>(() => {
  const heading = normalizedHeadingDeg.value;
  return Number.isInteger(heading) ? heading.toFixed(0) : heading.toFixed(1);
});

// Keep a continuous display angle instead of transitioning directly between
// normalised endpoints. For example, 359 -> 0 becomes 359 -> 360 (+1 deg),
// not a distracting 359-degree reverse sweep across the dial.
const displayRotationDeg = ref(normalizedHeadingDeg.value);

watch(
  normalizedHeadingDeg,
  (nextHeadingDeg, previousHeadingDeg) => {
    const rawDeltaDeg = nextHeadingDeg - previousHeadingDeg;
    let shortestDeltaDeg =
      ((((rawDeltaDeg + 180) % 360) + 360) % 360) - 180;

    // At the exactly-opposite heading, preserve the authored direction
    // instead of arbitrarily choosing the negative half-turn.
    if (shortestDeltaDeg === -180 && rawDeltaDeg > 0) {
      shortestDeltaDeg = 180;
    }

    displayRotationDeg.value += shortestDeltaDeg;
  },
  { flush: "sync" },
);

const needleTransform = computed<string>(
  () => `rotate(${displayRotationDeg.value}deg)`,
);

const accessibleLabel = computed<string>(
  () =>
    `${props.label}: ${headingText.value}\u00b0, ${cardinalDirection.value}`,
);

const tickAnglesDeg = [0, 45, 90, 135, 180, 225, 270, 315] as const;
</script>

<template>
  <figure
    class="relative size-[5.5rem] shrink-0"
    data-testid="compass-heading-dial"
    :data-heading-deg="normalizedHeadingDeg"
    role="img"
    :aria-label="accessibleLabel"
  >
    <svg
      viewBox="0 0 100 100"
      class="block size-full drop-shadow-[0_4px_8px_rgba(0,0,0,0.35)]"
      aria-hidden="true"
      focusable="false"
    >
      <defs>
        <radialGradient
          id="compass-dial-surface"
          cx="50%"
          cy="42%"
          r="62%"
        >
          <stop
            offset="0%"
            stop-color="#17191b"
          />
          <stop
            offset="72%"
            stop-color="#090a0b"
          />
          <stop
            offset="100%"
            stop-color="#010102"
          />
        </radialGradient>
      </defs>

      <circle
        cx="50"
        cy="50"
        r="47"
        fill="url(#compass-dial-surface)"
        stroke="#34343a"
        stroke-width="1.25"
      />
      <circle
        cx="50"
        cy="50"
        r="38.5"
        fill="none"
        stroke="#4fb8d6"
        stroke-opacity="0.16"
        stroke-width="0.8"
      />

      <g
        stroke="#8f98a6"
        stroke-linecap="round"
      >
        <line
          v-for="angleDeg in tickAnglesDeg"
          :key="angleDeg"
          x1="50"
          y1="7.5"
          x2="50"
          :y2="angleDeg % 90 === 0 ? 12.5 : 10.5"
          :stroke-opacity="angleDeg % 90 === 0 ? 0.72 : 0.36"
          :stroke-width="angleDeg % 90 === 0 ? 1.35 : 0.85"
          :transform="`rotate(${angleDeg} 50 50)`"
        />
      </g>

      <g
        fill="#8f98a6"
        font-family="JetBrains Mono, ui-monospace, monospace"
        font-size="7"
        font-weight="600"
        text-anchor="middle"
      >
        <text
          x="50"
          y="20"
          fill="#7ac9df"
          font-weight="700"
        >
          N
        </text>
        <text
          x="82"
          y="52.5"
        >
          E
        </text>
        <text
          x="50"
          y="86"
        >
          S
        </text>
        <text
          x="18"
          y="52.5"
        >
          W
        </text>
      </g>

      <g
        class="compass-heading-dial__needle"
        data-testid="compass-heading-needle"
        :style="{ transform: needleTransform }"
      >
        <path
          d="M50 18 L44.2 49.5 L50 45 L55.8 49.5 Z"
          fill="#4fb8d6"
          stroke="#7ac9df"
          stroke-width="0.7"
          stroke-linejoin="round"
        />
        <path
          d="M50 82 L45.7 50.5 L50 55 L54.3 50.5 Z"
          fill="#66707c"
          fill-opacity="0.72"
          stroke="#8f98a6"
          stroke-opacity="0.48"
          stroke-width="0.65"
          stroke-linejoin="round"
        />
        <circle
          cx="50"
          cy="50"
          r="4.4"
          fill="#101214"
          stroke="#4fb8d6"
          stroke-width="1.4"
        />
        <circle
          cx="50"
          cy="50"
          r="1.35"
          fill="#7ac9df"
        />
      </g>
    </svg>
  </figure>
</template>

<style scoped>
.compass-heading-dial__needle {
  transform-box: view-box;
  transform-origin: 50px 50px;
  transition: transform 180ms cubic-bezier(0.16, 1, 0.3, 1);
}

@media (prefers-reduced-motion: reduce) {
  .compass-heading-dial__needle {
    transition: none;
  }
}
</style>
