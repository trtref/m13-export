<script setup lang="ts">
import type { StageKind } from "@/api/propulsionPreview";

defineProps<{
  kind: StageKind;
  selected?: boolean;
}>();
</script>

<template>
  <svg
    class="h-8 w-full"
    :class="{ 'is-selected': selected }"
    viewBox="0 0 112 32"
    preserveAspectRatio="xMidYMid meet"
    aria-hidden="true"
    focusable="false"
    :data-testid="`propulsion-kind-glyph-${kind}`"
  >
    <g v-if="kind === 'solid'">
      <path d="M10 7H84V25H10Z" class="glyph-shell" />
      <path
        d="M17 10H75V22H17Z M25 14H72V18H25Z"
        fill-rule="evenodd"
        class="glyph-energy"
      />
      <path d="M84 11L103 6V26L84 21Z" class="glyph-shell" />
      <path d="M25 16H99" class="glyph-flow" />
    </g>

    <g v-else-if="kind === 'liquid'">
      <path
        d="M8 16C8 9 13 6 22 6H34C43 6 48 9 48 16S43 26 34 26H22C13 26 8 23 8 16Z"
        class="glyph-fuel"
      />
      <path
        d="M50 16C50 9 55 6 64 6H71C80 6 85 9 85 16S80 26 71 26H64C55 26 50 23 50 16Z"
        class="glyph-air"
      />
      <path d="M48 12H88V16M85 20H88V16" class="glyph-feed" />
      <path d="M88 11L103 7V25L88 21Z" class="glyph-shell" />
    </g>

    <g v-else-if="kind === 'hybrid'">
      <path
        d="M7 16C7 9 12 6 21 6H31C40 6 45 9 45 16S40 26 31 26H21C12 26 7 23 7 16Z"
        class="glyph-air"
      />
      <path d="M45 16H54" class="glyph-feed" />
      <path
        d="M54 7H87V25H54Z M59 14H84V18H59Z"
        fill-rule="evenodd"
        class="glyph-energy"
      />
      <path d="M87 11L104 7V25L87 21Z" class="glyph-shell" />
    </g>

    <g v-else-if="kind === 'turbofan'">
      <path
        d="M6 5H93L106 10V22L93 27H6C12 20 12 12 6 5Z"
        class="glyph-nacelle"
      />
      <circle cx="27" cy="16" r="11" class="glyph-air" />
      <path
        d="M27 5L30 14L27 27L24 18ZM16 16L25 13L38 16L29 19Z"
        class="glyph-air-fill"
      />
      <path d="M41 9H91M41 23H91" class="glyph-bypass" />
      <path d="M47 12H88V20H47Z" class="glyph-core" />
      <path d="M52 12L57 20M60 12L65 20M73 12L78 20" class="glyph-machinery" />
    </g>

    <g v-else-if="kind === 'turbojet'">
      <path d="M7 8L24 5H92L105 10V22L92 27H24L7 24Z" class="glyph-nacelle" />
      <path
        d="M25 8V24M32 8L38 24M41 8L47 24M50 8L56 24"
        class="glyph-machinery"
      />
      <path d="M60 9H77V23H60Z" class="glyph-energy" />
      <path d="M81 9L87 23M90 9L96 23" class="glyph-machinery" />
    </g>

    <g v-else-if="kind === 'ramjet'">
      <path d="M5 6L37 10L48 14V18L37 22L5 26L18 16Z" class="glyph-air" />
      <path d="M48 11H80V21H48Z" class="glyph-energy" />
      <path d="M80 11L106 5V27L80 21Z" class="glyph-shell" />
      <path d="M20 7L37 14M20 25L37 18" class="glyph-shock" />
    </g>

    <g v-else-if="kind === 'scramjet'">
      <path d="M5 5L32 10L47 13V19L32 22L12 28L25 16Z" class="glyph-air" />
      <path d="M47 12H82V20H47Z" class="glyph-energy" />
      <path d="M82 12L107 4V25L82 20Z" class="glyph-shell" />
      <path d="M14 6L34 14M24 5L43 13" class="glyph-shock" />
    </g>

    <g v-else>
      <path d="M8 7H95L105 12V20L95 25H8Z" class="glyph-inactive-shell" />
      <path d="M24 7V25M46 7V25M68 7V25M90 7V25" class="glyph-frame" />
      <path d="M50 11L60 21M60 11L50 21" class="glyph-absent" />
    </g>
  </svg>
</template>

<style scoped>
.glyph-shell,
.glyph-nacelle,
.glyph-inactive-shell,
.glyph-air,
.glyph-fuel,
.glyph-core,
.glyph-energy {
  vector-effect: non-scaling-stroke;
  stroke-width: 1.15;
}

.glyph-shell,
.glyph-nacelle {
  fill: rgba(117, 128, 145, 0.12);
  stroke: #7d8795;
}

.glyph-inactive-shell {
  fill: rgba(89, 97, 112, 0.06);
  stroke: #596170;
}

.glyph-air {
  fill: rgba(79, 184, 214, 0.1);
  stroke: #4fb8d6;
}

.glyph-fuel,
.glyph-energy {
  fill: rgba(252, 120, 64, 0.18);
  stroke: #d66d40;
}

.glyph-core {
  fill: #17191d;
  stroke: #7d8795;
}

.glyph-air-fill {
  fill: #4fb8d6;
  opacity: 0.5;
}

.glyph-flow,
.glyph-feed,
.glyph-bypass,
.glyph-machinery,
.glyph-shock,
.glyph-frame,
.glyph-absent {
  fill: none;
  vector-effect: non-scaling-stroke;
  stroke-linecap: round;
}

.glyph-flow,
.glyph-feed,
.glyph-bypass {
  stroke: #4fb8d6;
  stroke-width: 1;
}

.glyph-flow,
.glyph-bypass {
  opacity: 0.48;
}

.glyph-bypass {
  stroke-dasharray: 2.5 2;
}

.glyph-machinery {
  stroke: #a8b0bd;
  stroke-width: 1;
}

.glyph-shock {
  stroke: #7ac9df;
  stroke-width: 0.8;
  stroke-dasharray: 2 1.5;
}

.glyph-frame {
  stroke: #596170;
  stroke-width: 0.8;
}

.glyph-absent {
  stroke: #8f98a6;
  stroke-width: 1.3;
}

.is-selected .glyph-flow,
.is-selected .glyph-feed,
.is-selected .glyph-bypass {
  opacity: 1;
  filter: drop-shadow(0 0 2px rgba(79, 184, 214, 0.65));
}

.is-selected .glyph-energy,
.is-selected .glyph-fuel {
  stroke: #fc7840;
}
</style>
