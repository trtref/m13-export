<script setup lang="ts">
/**
 * MissionRegimeGeometry - compact engineering visual grammar for Stage 2
 * mission regimes.
 *
 * This component is deliberately self-contained: Page 2.1 only passes the
 * regime kind, while the drawing carries the richer trajectory cues.
 */
type VisualKind = "arc" | "glide" | "cruise" | "intercept" | "collection";

withDefaults(
  defineProps<{
    kind: VisualKind;
    variant?: "card" | "readout";
  }>(),
  {
    variant: "card",
  },
);

const gridX = [34, 66, 98, 130, 162, 194, 226, 258, 290, 322] as const;
const gridY = [24, 48, 72, 96, 120] as const;
</script>

<template>
  <div
    class="mission-regime-geometry relative overflow-hidden bg-[#03070a]"
    :data-variant="variant"
  >
    <svg
      class="absolute inset-0 h-full w-full"
      viewBox="0 0 360 150"
      preserveAspectRatio="none"
      aria-hidden="true"
    >
      <rect width="360" height="150" fill="#03070a" />
      <rect y="0" width="360" height="54" fill="#06202a" opacity=".24" />
      <rect y="54" width="360" height="50" fill="#061314" opacity=".2" />
      <rect y="104" width="360" height="46" fill="#07090a" opacity=".86" />

      <g class="grid-layer">
        <path
          v-for="x in gridX"
          :key="`x-${x}`"
          :d="`M${x} 10 V138`"
          class="grid-line"
        />
        <path
          v-for="y in gridY"
          :key="`y-${y}`"
          :d="`M16 ${y} H344`"
          class="grid-line"
        />
      </g>

      <g class="axis-layer">
        <path d="M30 128 H334" class="axis-line" />
        <path d="M30 128 V17" class="axis-line" />
        <path d="M334 128 l-7 -4 M334 128 l-7 4" class="axis-line" />
        <path d="M30 17 l-4 7 M30 17 l4 7" class="axis-line" />
        <text x="35" y="18" class="diagram-label">ALT</text>
        <text x="293" y="141" class="diagram-label muted">RANGE</text>
      </g>

      <path
        d="M0 134 C18 130 31 136 49 132 C74 126 94 136 119 131 C145 125 170 134 196 128 C224 122 252 132 279 126 C309 119 334 127 360 122 L360 150 L0 150 Z"
        class="terrain-fill"
      />
      <path
        d="M0 134 C18 130 31 136 49 132 C74 126 94 136 119 131 C145 125 170 134 196 128 C224 122 252 132 279 126 C309 119 334 127 360 122"
        class="terrain-line"
      />

      <g v-if="kind === 'arc'" class="regime-layer">
        <path
          d="M48 118 C90 54 133 24 178 31 C226 39 260 82 319 116"
          class="trail-shadow cyan"
        />
        <path
          d="M48 118 C90 54 133 24 178 31 C226 39 260 82 319 116"
          class="trail cyan"
        />
        <path d="M48 118 C78 73 105 46 135 34" class="trail amber thin" />
        <path d="M175 31 C221 38 258 82 319 116" class="trail amber dashed" />
        <path d="M176 31 V128" class="datum-line" />
        <path d="M92 62 H128" class="datum-line" />
        <path d="M280 103 C296 93 315 96 331 113" class="footprint" />
        <text x="155" y="25" class="diagram-label bright">APOGEE</text>
        <text x="80" y="58" class="diagram-label warning">MAX-Q</text>
        <text x="267" y="98" class="diagram-label warning">FOOTPRINT</text>
        <circle cx="48" cy="118" r="4" class="node cyan-fill" />
        <circle cx="319" cy="116" r="6" class="node amber-fill" />
        <g transform="translate(96 57) rotate(-38)" class="vehicle">
          <path d="M-23 -3 L12 -3 L24 0 L12 3 L-23 3 Z" />
          <path d="M-14 -3 L-23 -11 L-20 -2 Z" />
          <path d="M-14 3 L-23 11 L-20 2 Z" />
          <path d="M14 -3 L5 -10 L7 -3 Z" />
          <path d="M14 3 L5 10 L7 3 Z" />
          <path d="M-26 -6 C-36 -2 -36 2 -26 6" class="plume" />
        </g>
        <g transform="translate(292 105) rotate(31)" class="vehicle terminal">
          <path d="M-20 -2.5 L10 -2.5 L20 0 L10 2.5 L-20 2.5 Z" />
          <path d="M-11 -2.5 L-18 -9 L-16 -2 Z" />
          <path d="M-11 2.5 L-18 9 L-16 2 Z" />
        </g>
      </g>

      <g v-else-if="kind === 'glide'" class="regime-layer">
        <path
          d="M82 110 C105 53 130 32 161 45 C192 58 229 61 324 34 L329 47 C234 76 195 73 156 60 C126 49 106 66 93 116 Z"
          class="corridor green-fill"
        />
        <path
          d="M82 110 C105 53 130 32 161 45 C192 58 229 61 324 34"
          class="trail cyan"
        />
        <path
          d="M93 116 C106 66 126 49 156 60 C195 73 234 76 329 47"
          class="trail green dashed"
        />
        <path d="M158 45 L157 128" class="datum-line" />
        <path d="M207 64 H279" class="datum-line" />
        <text x="135" y="38" class="diagram-label bright">HANDOFF</text>
        <text x="213" y="58" class="diagram-label green">L/D CORRIDOR</text>
        <text x="257" y="29" class="diagram-label muted">THERMAL LIMIT</text>
        <circle cx="82" cy="110" r="4" class="node cyan-fill" />
        <path d="M309 31 L324 34 L313 45" class="arrow green-stroke" />
        <g transform="translate(226 62) rotate(-12)" class="lifting-body">
          <path d="M-24 -3 L10 -5 L24 0 L10 5 L-24 3 Z" />
          <path d="M-2 -4 L-25 -17 L-12 -2 Z" />
          <path d="M-2 4 L-25 17 L-12 2 Z" />
          <path d="M11 -4 L2 -14 L5 -4 Z" />
          <path d="M11 4 L2 14 L5 4 Z" />
        </g>
      </g>

      <g v-else-if="kind === 'cruise'" class="regime-layer">
        <rect
          x="54"
          y="58"
          width="248"
          height="27"
          rx="3"
          class="corridor blue-fill"
        />
        <path d="M54 58 H302 M54 85 H302" class="datum-line" />
        <path
          d="M40 73 C78 68 106 69 139 72 C181 76 209 73 241 66 C269 61 293 60 322 64"
          class="trail cyan"
        />
        <path
          d="M42 91 C85 88 125 89 166 92 C217 96 262 86 322 84"
          class="trail cyan dashed low"
        />
        <path d="M94 47 V117 M199 47 V117 M286 47 V117" class="datum-line" />
        <circle cx="94" cy="71" r="3" class="node cyan-fill" />
        <circle cx="199" cy="74" r="3" class="node cyan-fill" />
        <circle cx="286" cy="62" r="3" class="node cyan-fill" />
        <text x="61" y="53" class="diagram-label bright">ALT HOLD BAND</text>
        <text x="198" y="105" class="diagram-label muted">TERRAIN MARGIN</text>
        <text x="264" y="57" class="diagram-label bright">M 0.8-2</text>
        <g transform="translate(171 73) rotate(4)" class="cruise-body">
          <path d="M-30 -3 L17 -4 L31 0 L17 4 L-30 3 Z" />
          <path d="M-5 -3 L-35 -20 L-20 -2 Z" />
          <path d="M-5 3 L-35 20 L-20 2 Z" />
          <path d="M18 -3 L6 -15 L10 -3 Z" />
          <path d="M18 3 L6 15 L10 3 Z" />
          <path d="M-33 -5 C-39 -2 -39 2 -33 5" class="jet-wake" />
        </g>
      </g>

      <g v-else-if="kind === 'intercept'" class="regime-layer">
        <path
          d="M45 118 C87 82 130 58 178 51 C219 45 253 35 318 24"
          class="trail-shadow cyan"
        />
        <path
          d="M45 118 C87 82 130 58 178 51 C219 45 253 35 318 24"
          class="trail cyan"
        />
        <path
          d="M319 27 C275 47 238 67 187 82 C142 95 100 105 55 119"
          class="trail amber dashed"
        />
        <path d="M163 55 L223 19 L247 58 Z" class="seeker-cone" />
        <path d="M179 51 L238 38" class="datum-line green" />
        <circle cx="179" cy="51" r="18" class="intercept-ring" />
        <circle cx="179" cy="51" r="4" class="node green-fill" />
        <path d="M157 51 H202 M179 29 V73" class="datum-line green" />
        <text x="187" y="45" class="diagram-label green">PIP</text>
        <text x="226" y="35" class="diagram-label muted">LOS</text>
        <text x="72" y="80" class="diagram-label bright">CLOSING V</text>
        <g transform="translate(119 69) rotate(-27)" class="vehicle">
          <path d="M-24 -3 L13 -3 L25 0 L13 3 L-24 3 Z" />
          <path d="M-12 -3 L-23 -12 L-20 -2 Z" />
          <path d="M-12 3 L-23 12 L-20 2 Z" />
          <path d="M13 -3 L3 -12 L6 -3 Z" />
          <path d="M13 3 L3 12 L6 3 Z" />
          <path d="M-27 -6 C-36 -2 -36 2 -27 6" class="plume" />
        </g>
        <g transform="translate(269 47) rotate(154)" class="target-body">
          <path d="M-21 -3 L12 -3 L23 0 L12 3 L-21 3 Z" />
          <path d="M-5 -3 L-22 -13 L-16 -2 Z" />
          <path d="M-5 3 L-22 13 L-16 2 Z" />
        </g>
      </g>

      <g v-else class="regime-layer">
        <path
          d="M106 104 C113 57 140 27 178 26 C217 25 239 56 229 91 C220 122 184 123 157 105"
          class="trail-shadow cyan"
        />
        <path
          d="M106 104 C113 57 140 27 178 26 C217 25 239 56 229 91 C220 122 184 123 157 105"
          class="trail cyan"
        />
        <path
          d="M147 58 L104 129 M171 57 L151 131 M196 60 L218 130"
          class="sensor-ray"
        />
        <path d="M89 129 C127 114 176 113 233 129" class="footprint dashed" />
        <ellipse cx="159" cy="126" rx="54" ry="9" class="swath-fill" />
        <path d="M143 41 C168 52 193 52 218 41" class="datum-line green" />
        <text x="142" y="38" class="diagram-label green">SAMPLE WINDOW</text>
        <text x="88" y="121" class="diagram-label warning">SENSOR SWATH</text>
        <text x="232" y="78" class="diagram-label muted">TM LINK</text>
        <circle cx="174" cy="58" r="6" class="node cyan-fill" />
        <circle cx="174" cy="58" r="18" class="payload-ring" />
        <path
          d="M232 72 l14 -6 M235 80 l18 -2 M231 88 l14 6"
          class="telemetry"
        />
        <g transform="translate(174 58) rotate(15)" class="sounding-body">
          <path d="M-20 -3 L10 -3 L21 0 L10 3 L-20 3 Z" />
          <path d="M-8 -3 L-18 -11 L-16 -2 Z" />
          <path d="M-8 3 L-18 11 L-16 2 Z" />
        </g>
      </g>
    </svg>
  </div>
</template>

<style scoped>
.mission-regime-geometry {
  box-shadow: inset 0 0 0 1px rgba(148, 163, 184, 0.08);
}

.mission-regime-geometry[data-variant="readout"] {
  background: #020507;
  box-shadow:
    inset 0 1px 0 rgba(148, 163, 184, 0.08),
    inset 0 -1px 0 rgba(148, 163, 184, 0.08);
}

.mission-regime-geometry[data-variant="readout"] .grid-line {
  stroke: rgba(148, 163, 184, 0.1);
}

.mission-regime-geometry[data-variant="readout"] .trail {
  stroke-width: 2.8;
}

.mission-regime-geometry[data-variant="readout"] .trail-shadow {
  opacity: 0.08;
}

.mission-regime-geometry[data-variant="readout"] .cyan,
.mission-regime-geometry[data-variant="readout"] .green,
.mission-regime-geometry[data-variant="readout"] .amber {
  filter: none;
}

.mission-regime-geometry[data-variant="readout"] .vehicle,
.mission-regime-geometry[data-variant="readout"] .target-body,
.mission-regime-geometry[data-variant="readout"] .cruise-body,
.mission-regime-geometry[data-variant="readout"] .lifting-body,
.mission-regime-geometry[data-variant="readout"] .sounding-body {
  fill: rgba(203, 213, 225, 0.72);
  filter: none;
}

.mission-regime-geometry[data-variant="readout"] .diagram-label {
  fill: rgba(148, 163, 184, 0.66);
  font-weight: 500;
}

.mission-regime-geometry[data-variant="readout"] .diagram-label.bright,
.mission-regime-geometry[data-variant="readout"] .diagram-label.warning,
.mission-regime-geometry[data-variant="readout"] .diagram-label.green {
  fill: rgba(203, 213, 225, 0.78);
}

.grid-line {
  fill: none;
  stroke: rgba(148, 163, 184, 0.13);
  stroke-width: 0.7;
}

.axis-line,
.datum-line {
  fill: none;
  stroke: rgba(148, 163, 184, 0.42);
  stroke-width: 0.9;
  stroke-dasharray: 4 5;
  stroke-linecap: round;
}

.datum-line.green {
  stroke: rgba(30, 230, 168, 0.72);
}

.terrain-fill {
  fill: rgba(19, 24, 27, 0.94);
}

.terrain-line {
  fill: none;
  stroke: rgba(148, 163, 184, 0.48);
  stroke-width: 1.2;
}

.trail,
.trail-shadow {
  fill: none;
  stroke-linecap: round;
  stroke-linejoin: round;
}

.trail {
  stroke-width: 3.4;
}

.trail-shadow {
  stroke-width: 10;
  opacity: 0.14;
}

.trail.thin {
  stroke-width: 2.1;
}

.trail.low {
  stroke-width: 1.6;
  opacity: 0.58;
}

.trail.dashed,
.footprint.dashed {
  stroke-dasharray: 7 7;
}

.cyan {
  stroke: #4fb8d6;
  filter: drop-shadow(0 0 5px rgba(79, 184, 214, 0.45));
}

.green {
  stroke: #1ee6a8;
  filter: drop-shadow(0 0 5px rgba(30, 230, 168, 0.36));
}

.amber {
  stroke: #f6c85f;
  filter: drop-shadow(0 0 5px rgba(246, 200, 95, 0.42));
}

.corridor.green-fill,
.swath-fill {
  fill: rgba(30, 230, 168, 0.13);
  stroke: rgba(30, 230, 168, 0.28);
  stroke-width: 1;
}

.corridor.blue-fill {
  fill: rgba(79, 184, 214, 0.1);
  stroke: rgba(79, 184, 214, 0.28);
  stroke-width: 1;
}

.seeker-cone {
  fill: rgba(30, 230, 168, 0.1);
  stroke: rgba(30, 230, 168, 0.32);
  stroke-width: 1;
}

.footprint {
  fill: none;
  stroke: rgba(246, 200, 95, 0.82);
  stroke-width: 1.5;
  stroke-linecap: round;
}

.sensor-ray {
  fill: none;
  stroke: rgba(246, 200, 95, 0.74);
  stroke-width: 1.2;
  stroke-linecap: round;
}

.telemetry {
  fill: none;
  stroke: rgba(148, 163, 184, 0.7);
  stroke-width: 1.4;
  stroke-linecap: round;
}

.intercept-ring,
.payload-ring {
  fill: none;
  stroke: rgba(30, 230, 168, 0.78);
  stroke-width: 1.4;
}

.arrow {
  fill: none;
  stroke-width: 2;
  stroke-linecap: round;
  stroke-linejoin: round;
}

.green-stroke {
  stroke: #1ee6a8;
}

.node {
  stroke: rgba(3, 7, 10, 0.95);
  stroke-width: 1.5;
}

.cyan-fill {
  fill: #4fb8d6;
}

.amber-fill {
  fill: #f6c85f;
}

.green-fill {
  fill: #1ee6a8;
}

.diagram-label {
  fill: rgba(203, 213, 225, 0.72);
  font-family: "IBM Plex Sans", "IBM Plex Sans Arabic", system-ui, sans-serif;
  font-size: 7px;
  font-weight: 600;
  letter-spacing: 0;
}

.diagram-label.bright {
  fill: rgba(226, 232, 240, 0.9);
}

.diagram-label.muted {
  fill: rgba(148, 163, 184, 0.68);
}

.diagram-label.warning {
  fill: rgba(246, 200, 95, 0.9);
}

.diagram-label.green {
  fill: rgba(30, 230, 168, 0.92);
}

.vehicle,
.target-body,
.cruise-body,
.lifting-body,
.sounding-body {
  fill: rgba(226, 232, 240, 0.9);
  stroke: rgba(15, 23, 42, 0.8);
  stroke-width: 0.7;
  filter: drop-shadow(0 1px 4px rgba(0, 0, 0, 0.5));
}

.vehicle.terminal {
  fill: rgba(246, 200, 95, 0.9);
}

.plume {
  fill: none;
  stroke: rgba(246, 200, 95, 0.86);
  stroke-width: 1.3;
}

.jet-wake {
  fill: none;
  stroke: rgba(79, 184, 214, 0.68);
  stroke-width: 1.2;
}
</style>
