<script setup lang="ts">
import { computed, ref } from 'vue'

import { t } from '@/i18n/useI18n'
import type { AblationMaterial, ThermalSpec } from '@/types/vehicle'

type LayerKey = 'tps' | 'substrate' | 'interior'
type SourceKind = 'rocket' | 'authored' | 'inherited'

const props = defineProps<{
  thermal: ThermalSpec
  stageName: string
  stageNumber: number
  sourceKind: SourceKind
  frameDiameterM?: number | null
}>()

const MATERIAL_PALETTES: Record<
  AblationMaterial,
  { shell: string; edge: string; glow: string }
> = {
  'carbon-carbon': {
    shell: '#8b5a45',
    edge: '#d18a62',
    glow: 'rgba(209, 138, 98, 0.24)',
  },
  pica: {
    shell: '#9b7134',
    edge: '#e0ad5c',
    glow: 'rgba(224, 173, 92, 0.24)',
  },
  'silica-phenolic': {
    shell: '#a88b58',
    edge: '#efd493',
    glow: 'rgba(239, 212, 147, 0.22)',
  },
  cork: {
    shell: '#96653e',
    edge: '#d99a62',
    glow: 'rgba(217, 154, 98, 0.22)',
  },
}

const selectedLayer = ref<LayerKey>('tps')
const hoveredLayer = ref<LayerKey | null>(null)
const focusedLayer = ref<LayerKey | null>(null)

const inspectedLayer = computed(
  () => hoveredLayer.value ?? focusedLayer.value ?? selectedLayer.value,
)
const palette = computed(() => MATERIAL_PALETTES[props.thermal.ablationMaterial])
const materialLabel = computed(() =>
  t(`thermalBody.matLabel.${props.thermal.ablationMaterial}`),
)

const thicknessNorm = computed(() =>
  Math.min(1, Math.max(0, (props.thermal.tpsThicknessMm - 1) / 49)),
)
const radiusNorm = computed(() =>
  Math.min(1, Math.max(0, (props.thermal.noseRadiusM - 0.001) / 0.999)),
)

// The shell remains inspectable throughout the authored 1–50 mm envelope.
// It is intentionally a display projection, not a geometry/physics result.
const shellThicknessPx = computed(() => 8 + thicknessNorm.value * 32)
const substrateThicknessPx = 9
const centerY = 170
const bodyHalfHeight = 106
const baseX = 560
const tipX = computed(() => 92 + radiusNorm.value * 40)
const tipHalfHeight = computed(() => 4 + radiusNorm.value * 36)
const radiusDimensionPx = computed(() => 24 + radiusNorm.value * 88)

function sectionPath(inset: number): string {
  const top = centerY - bodyHalfHeight + inset
  const bottom = centerY + bodyHalfHeight - inset
  const localTipX = tipX.value + inset * 0.78
  const localTipHalf = Math.max(2, tipHalfHeight.value - inset * 0.12)
  const shoulderX = baseX - inset * 0.42
  const upperControlY = centerY - 58 - radiusNorm.value * 18 + inset
  const lowerControlY = centerY + 58 + radiusNorm.value * 18 - inset

  return [
    `M ${shoulderX.toFixed(2)} ${top.toFixed(2)}`,
    `C ${(baseX - 145).toFixed(2)} ${top.toFixed(2)}, ${(tipX.value + 108).toFixed(2)} ${upperControlY.toFixed(2)}, ${localTipX.toFixed(2)} ${(centerY - localTipHalf).toFixed(2)}`,
    `Q ${(localTipX - 18 - radiusNorm.value * 14).toFixed(2)} ${centerY.toFixed(2)}, ${localTipX.toFixed(2)} ${(centerY + localTipHalf).toFixed(2)}`,
    `C ${(tipX.value + 108).toFixed(2)} ${lowerControlY.toFixed(2)}, ${(baseX - 145).toFixed(2)} ${bottom.toFixed(2)}, ${shoulderX.toFixed(2)} ${bottom.toFixed(2)}`,
    'Z',
  ].join(' ')
}

const outerPath = computed(() => sectionPath(0))
const substratePath = computed(() => sectionPath(shellThicknessPx.value))
const interiorPath = computed(() =>
  sectionPath(shellThicknessPx.value + substrateThicknessPx),
)

const validFrameDiameterM = computed(() => {
  const diameter = props.frameDiameterM
  return diameter != null && Number.isFinite(diameter) && diameter > 0
    ? diameter
    : null
})

const visualMagnification = computed(() => {
  if (validFrameDiameterM.value == null) return null
  const trueThicknessPx =
    (props.thermal.tpsThicknessMm / 1000 / validFrameDiameterM.value) *
    (bodyHalfHeight * 2)
  if (trueThicknessPx <= 0) return null
  const ratio = shellThicknessPx.value / trueThicknessPx
  return ratio > 1.05 ? ratio : null
})

const sourceLabel = computed(() =>
  t(`thermalBody.preview.sources.${props.sourceKind}`),
)
const stageIdentity = computed(() =>
  t('thermalBody.preview.stageIdentity', {
    number: props.stageNumber,
    name: props.stageName,
  }),
)

const inspectionTitle = computed(() => {
  if (inspectedLayer.value === 'tps') return materialLabel.value
  return t(`thermalBody.preview.layers.${inspectedLayer.value}.title`)
})
const inspectionDescription = computed(() =>
  inspectedLayer.value === 'tps'
    ? t('thermalBody.preview.layers.tps.description', {
        thickness: props.thermal.tpsThicknessMm.toFixed(1),
      })
    : t(`thermalBody.preview.layers.${inspectedLayer.value}.description`),
)

const diagramAlternative = computed(() =>
  t('thermalBody.preview.diagramAlternative', {
    stage: props.stageName,
    state: t(
      props.thermal.enableAblation
        ? 'thermalBody.preview.active'
        : 'thermalBody.preview.inactive',
    ),
    material: materialLabel.value,
    thickness: props.thermal.tpsThicknessMm.toFixed(1),
    radius: props.thermal.noseRadiusM.toFixed(3),
    source: sourceLabel.value,
  }),
)

function inspect(layer: LayerKey): void {
  selectedLayer.value = layer
}

function isInspected(layer: LayerKey): boolean {
  return inspectedLayer.value === layer
}
</script>

<template>
  <article
    class="tps-section"
    :class="{ 'tps-section--inactive': !thermal.enableAblation }"
    :data-material="thermal.ablationMaterial"
    :data-enabled="thermal.enableAblation"
    :data-shell-thickness="shellThicknessPx.toFixed(2)"
    :data-tip-radius="radiusDimensionPx.toFixed(2)"
    data-testid="tps-nose-section"
    :style="{
      '--tps-shell': palette.shell,
      '--tps-edge': palette.edge,
      '--tps-glow': palette.glow,
    }"
  >
    <header class="tps-section__header">
      <div>
        <p class="tps-section__eyebrow">
          {{ t('thermalBody.preview.eyebrow') }}
        </p>
        <h3>{{ t('thermalBody.preview.title') }}</h3>
        <p class="tps-section__stage" data-testid="tps-stage-identity">
          {{ stageIdentity }}
        </p>
      </div>
      <span
        class="tps-section__state"
        :class="thermal.enableAblation ? 'tps-section__state--active' : ''"
        data-testid="tps-activation-state"
      >
        <span aria-hidden="true" />
        {{
          t(
            thermal.enableAblation
              ? 'thermalBody.preview.active'
              : 'thermalBody.preview.inactive',
          )
        }}
      </span>
    </header>

    <div class="tps-section__plate">
      <svg
        viewBox="0 0 640 340"
        role="img"
        :aria-labelledby="`tps-diagram-title-${stageNumber}`"
        :aria-describedby="`tps-diagram-desc-${stageNumber}`"
        data-testid="tps-section-diagram"
        dir="ltr"
      >
        <title :id="`tps-diagram-title-${stageNumber}`">
          {{ t('thermalBody.preview.diagramTitle') }}
        </title>
        <desc :id="`tps-diagram-desc-${stageNumber}`">
          {{ diagramAlternative }}
        </desc>
        <defs>
          <pattern
            id="tps-hatch"
            width="9"
            height="9"
            patternUnits="userSpaceOnUse"
            patternTransform="rotate(28)"
          >
            <rect width="9" height="9" fill="var(--tps-shell)" />
            <line
              x1="0"
              y1="0"
              x2="0"
              y2="9"
              stroke="var(--tps-edge)"
              stroke-width="2"
              stroke-opacity="0.48"
            />
          </pattern>
          <marker
            id="tps-arrow"
            viewBox="0 0 8 8"
            refX="4"
            refY="4"
            markerWidth="6"
            markerHeight="6"
            orient="auto-start-reverse"
          >
            <path d="M 0 0 L 8 4 L 0 8 Z" fill="#56c9e9" />
          </marker>
          <filter id="tps-shell-glow" x="-30%" y="-30%" width="160%" height="160%">
            <feDropShadow
              dx="0"
              dy="0"
              stdDeviation="5"
              flood-color="var(--tps-edge)"
              flood-opacity="0.38"
            />
          </filter>
        </defs>

        <g class="tps-section__grid" aria-hidden="true">
          <line v-for="x in [80, 160, 240, 320, 400, 480, 560]" :key="`x-${x}`" :x1="x" y1="30" :x2="x" y2="310" />
          <line v-for="y in [64, 117, 170, 223, 276]" :key="`y-${y}`" x1="40" :y1="y" x2="600" :y2="y" />
        </g>

        <g
          class="tps-section__layer tps-section__layer--tps"
          :class="{ 'tps-section__layer--inspected': isInspected('tps') }"
          role="button"
          tabindex="0"
          :aria-label="t('thermalBody.preview.inspectLayer', { layer: materialLabel })"
          @mouseenter="hoveredLayer = 'tps'"
          @mouseleave="hoveredLayer = null"
          @focus="focusedLayer = 'tps'"
          @blur="focusedLayer = null"
          @click="inspect('tps')"
          @keydown.enter.prevent="inspect('tps')"
          @keydown.space.prevent="inspect('tps')"
        >
          <path :d="outerPath" fill="url(#tps-hatch)" />
        </g>
        <g
          class="tps-section__layer tps-section__layer--substrate"
          :class="{ 'tps-section__layer--inspected': isInspected('substrate') }"
          role="button"
          tabindex="0"
          :aria-label="t('thermalBody.preview.inspectLayer', { layer: t('thermalBody.preview.layers.substrate.title') })"
          @mouseenter="hoveredLayer = 'substrate'"
          @mouseleave="hoveredLayer = null"
          @focus="focusedLayer = 'substrate'"
          @blur="focusedLayer = null"
          @click="inspect('substrate')"
          @keydown.enter.prevent="inspect('substrate')"
          @keydown.space.prevent="inspect('substrate')"
        >
          <path :d="substratePath" fill="#4d5660" />
        </g>
        <g
          class="tps-section__layer tps-section__layer--interior"
          :class="{ 'tps-section__layer--inspected': isInspected('interior') }"
          role="button"
          tabindex="0"
          :aria-label="t('thermalBody.preview.inspectLayer', { layer: t('thermalBody.preview.layers.interior.title') })"
          @mouseenter="hoveredLayer = 'interior'"
          @mouseleave="hoveredLayer = null"
          @focus="focusedLayer = 'interior'"
          @blur="focusedLayer = null"
          @click="inspect('interior')"
          @keydown.enter.prevent="inspect('interior')"
          @keydown.space.prevent="inspect('interior')"
        >
          <path :d="interiorPath" fill="#11171c" />
        </g>

        <line
          x1="48"
          :y1="centerY"
          x2="594"
          :y2="centerY"
          class="tps-section__centerline"
          aria-hidden="true"
        />
        <text x="558" :y="centerY - 7" class="tps-section__center-label">
          {{ t('thermalBody.preview.centerline') }}
        </text>

        <g class="tps-section__dimension" data-testid="tps-thickness-dimension">
          <line
            x1="470"
            :y1="centerY - bodyHalfHeight"
            x2="470"
            :y2="centerY - bodyHalfHeight + shellThicknessPx"
            marker-start="url(#tps-arrow)"
            marker-end="url(#tps-arrow)"
          />
          <text x="482" :y="centerY - bodyHalfHeight + shellThicknessPx / 2 + 4">
            {{ thermal.tpsThicknessMm.toFixed(1) }} mm
          </text>
        </g>

        <g class="tps-section__dimension" data-testid="tps-radius-dimension">
          <line
            :x1="tipX"
            :y1="centerY"
            :x2="tipX + radiusDimensionPx"
            :y2="centerY"
            marker-start="url(#tps-arrow)"
            marker-end="url(#tps-arrow)"
          />
          <line
            :x1="tipX + radiusDimensionPx"
            :y1="centerY - 34"
            :x2="tipX + radiusDimensionPx"
            :y2="centerY + 34"
          />
          <text :x="tipX + radiusDimensionPx / 2" :y="centerY + 23" text-anchor="middle">
            R {{ thermal.noseRadiusM.toFixed(3) }} m
          </text>
        </g>
      </svg>

      <p class="sr-only" data-testid="tps-diagram-text-alternative">
        {{ diagramAlternative }}
      </p>

      <div class="tps-section__scale" data-testid="tps-scale-disclosure">
        <span>{{ t('thermalBody.preview.notToScale') }}</span>
        <strong v-if="visualMagnification != null">
          {{
            t('thermalBody.preview.visualMagnification', {
              factor: visualMagnification.toFixed(1),
            })
          }}
        </strong>
        <span v-if="validFrameDiameterM != null">
          {{
            t('thermalBody.preview.frameDiameter', {
              diameter: validFrameDiameterM.toFixed(3),
            })
          }}
        </span>
      </div>
    </div>

    <dl class="tps-section__readouts">
      <div>
        <dt>{{ t('thermalBody.preview.material') }}</dt>
        <dd data-testid="tps-material-readout">{{ materialLabel }}</dd>
      </div>
      <div>
        <dt>{{ t('thermalBody.preview.thickness') }}</dt>
        <dd data-testid="tps-thickness-readout">
          {{ thermal.tpsThicknessMm.toFixed(1) }} <small>mm</small>
        </dd>
      </div>
      <div>
        <dt>{{ t('thermalBody.preview.noseRadius') }}</dt>
        <dd data-testid="tps-radius-readout">
          {{ thermal.noseRadiusM.toFixed(3) }} <small>m</small>
        </dd>
        <p>{{ t('thermalBody.preview.runtimeCaveat') }}</p>
      </div>
    </dl>

    <section class="tps-section__inspection" aria-live="polite">
      <div class="tps-section__layer-buttons" :aria-label="t('thermalBody.preview.layersLabel')">
        <button
          v-for="layer in (['tps', 'substrate', 'interior'] as const)"
          :key="layer"
          type="button"
          :class="{ 'tps-section__layer-button--active': isInspected(layer) }"
          :aria-pressed="selectedLayer === layer"
          :data-testid="`tps-layer-${layer}`"
          @mouseenter="hoveredLayer = layer"
          @mouseleave="hoveredLayer = null"
          @focus="focusedLayer = layer"
          @blur="focusedLayer = null"
          @click="inspect(layer)"
        >
          <span :class="`tps-section__swatch tps-section__swatch--${layer}`" aria-hidden="true" />
          {{
            layer === 'tps'
              ? materialLabel
              : t(`thermalBody.preview.layers.${layer}.title`)
          }}
        </button>
      </div>
      <div class="tps-section__inspection-copy" data-testid="tps-layer-inspector">
        <span>{{ t('thermalBody.preview.inspecting') }}</span>
        <strong>{{ inspectionTitle }}</strong>
        <p>{{ inspectionDescription }}</p>
      </div>
    </section>

    <footer class="tps-section__provenance">
      <p data-testid="tps-source-disclosure">
        <span>{{ t('thermalBody.preview.source') }}</span>
        <strong>{{ sourceLabel }}</strong>
      </p>
      <p v-if="!thermal.enableAblation" data-testid="tps-inactive-disclosure">
        {{ t('thermalBody.preview.inactiveStored') }}
      </p>
    </footer>
  </article>
</template>

<style scoped>
.tps-section {
  --tps-cyan: #56c9e9;
  --tps-line: rgba(143, 164, 177, 0.19);
  min-width: 0;
  overflow: hidden;
  border: 1px solid rgba(86, 201, 233, 0.22);
  border-radius: 0.55rem;
  background:
    linear-gradient(180deg, rgba(86, 201, 233, 0.04), transparent 22%),
    #0b1014;
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.035),
    0 18px 42px rgba(0, 0, 0, 0.28);
}

.tps-section__header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 1rem;
  padding: 1rem 1rem 0.8rem;
  border-bottom: 1px solid var(--tps-line);
}

.tps-section__eyebrow {
  margin: 0 0 0.22rem;
  color: var(--tps-cyan);
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.62rem;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

.tps-section h3 {
  margin: 0;
  color: #eef5f7;
  font-size: 0.95rem;
  font-weight: 500;
}

.tps-section__stage {
  margin: 0.3rem 0 0;
  color: #8fa4b1;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.67rem;
}

.tps-section__state {
  display: inline-flex;
  flex-shrink: 0;
  align-items: center;
  gap: 0.38rem;
  border: 1px solid rgba(143, 164, 177, 0.25);
  border-radius: 0.25rem;
  padding: 0.28rem 0.46rem;
  color: #8fa4b1;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.62rem;
  letter-spacing: 0.06em;
  text-transform: uppercase;
}

.tps-section__state span {
  width: 0.38rem;
  height: 0.38rem;
  border-radius: 50%;
  background: currentColor;
}

.tps-section__state--active {
  border-color: rgba(86, 201, 233, 0.38);
  color: var(--tps-cyan);
}

.tps-section__plate {
  position: relative;
  padding: 0.45rem 0.55rem 0;
  background:
    radial-gradient(circle at 28% 48%, var(--tps-glow), transparent 30%),
    linear-gradient(90deg, rgba(255, 255, 255, 0.018) 1px, transparent 1px);
  background-size: auto, 32px 100%;
}

.tps-section svg {
  display: block;
  width: 100%;
  height: auto;
  min-height: 13.5rem;
  max-height: 20rem;
}

.tps-section__grid line {
  stroke: rgba(143, 164, 177, 0.1);
  stroke-width: 1;
  vector-effect: non-scaling-stroke;
}

.tps-section__layer {
  cursor: pointer;
  opacity: 0.92;
  outline: none;
  transition:
    opacity 150ms ease,
    filter 150ms ease;
}

.tps-section__layer path {
  stroke: rgba(234, 246, 249, 0.18);
  stroke-width: 1.5;
  vector-effect: non-scaling-stroke;
}

.tps-section__layer--inspected {
  opacity: 1;
  filter: url(#tps-shell-glow);
}

.tps-section__layer:focus-visible path {
  stroke: var(--tps-cyan);
  stroke-width: 2.5;
}

.tps-section__centerline {
  stroke: rgba(86, 201, 233, 0.42);
  stroke-width: 1;
  stroke-dasharray: 6 6;
  vector-effect: non-scaling-stroke;
}

.tps-section__center-label,
.tps-section__dimension text {
  fill: #77a1b1;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 10px;
  letter-spacing: 0.04em;
}

.tps-section__dimension line {
  stroke: var(--tps-cyan);
  stroke-width: 1.15;
  vector-effect: non-scaling-stroke;
}

.tps-section__scale {
  display: flex;
  flex-wrap: wrap;
  gap: 0.35rem 0.8rem;
  margin: -0.2rem 0.4rem 0.7rem;
  color: #718691;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.58rem;
}

.tps-section__scale strong {
  color: #d7a563;
  font-weight: 500;
}

.tps-section__readouts {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  margin: 0;
  border-top: 1px solid var(--tps-line);
  border-bottom: 1px solid var(--tps-line);
}

.tps-section__readouts > div {
  min-width: 0;
  padding: 0.75rem 0.85rem;
}

.tps-section__readouts > div + div {
  border-inline-start: 1px solid var(--tps-line);
}

.tps-section__readouts dt,
.tps-section__inspection-copy > span,
.tps-section__provenance span {
  color: #718691;
  font-size: 0.6rem;
  letter-spacing: 0.06em;
  text-transform: uppercase;
}

.tps-section__readouts dd {
  overflow-wrap: anywhere;
  margin: 0.2rem 0 0;
  color: #eef5f7;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.82rem;
  font-variant-numeric: tabular-nums;
}

.tps-section__readouts small {
  color: #8fa4b1;
  font-size: 0.62rem;
}

.tps-section__readouts p {
  margin: 0.35rem 0 0;
  color: #a98a5f;
  font-size: 0.56rem;
  line-height: 1.45;
}

.tps-section__inspection {
  display: grid;
  grid-template-columns: minmax(0, 0.9fr) minmax(0, 1.1fr);
  gap: 0.8rem;
  padding: 0.85rem;
}

.tps-section__layer-buttons {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 0.35rem;
}

.tps-section__layer-buttons button {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 0.5rem;
  border: 1px solid transparent;
  border-radius: 0.25rem;
  padding: 0.36rem 0.45rem;
  background: transparent;
  color: #8fa4b1;
  font-size: 0.67rem;
  text-align: start;
  transition:
    border-color 150ms ease,
    background 150ms ease,
    color 150ms ease;
}

.tps-section__layer-buttons button:hover,
.tps-section__layer-buttons button:focus-visible,
.tps-section__layer-button--active {
  border-color: rgba(86, 201, 233, 0.28) !important;
  background: rgba(86, 201, 233, 0.07) !important;
  color: #eef5f7 !important;
  outline: none;
}

.tps-section__swatch {
  width: 1.2rem;
  height: 0.34rem;
  flex-shrink: 0;
  border: 1px solid rgba(255, 255, 255, 0.24);
}

.tps-section__swatch--tps {
  background: var(--tps-shell);
  box-shadow: 0 0 8px var(--tps-glow);
}

.tps-section__swatch--substrate {
  background: #4d5660;
}

.tps-section__swatch--interior {
  background: #11171c;
}

.tps-section__inspection-copy {
  min-width: 0;
  border-inline-start: 1px solid var(--tps-line);
  padding-inline-start: 0.8rem;
}

.tps-section__inspection-copy strong {
  display: block;
  margin-top: 0.25rem;
  color: #eef5f7;
  font-size: 0.74rem;
  font-weight: 500;
}

.tps-section__inspection-copy p {
  margin: 0.35rem 0 0;
  color: #8fa4b1;
  font-size: 0.65rem;
  line-height: 1.55;
}

.tps-section__provenance {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 0.4rem 1rem;
  border-top: 1px solid var(--tps-line);
  padding: 0.7rem 0.85rem;
  background: rgba(255, 255, 255, 0.018);
}

.tps-section__provenance p {
  margin: 0;
  color: #8fa4b1;
  font-size: 0.62rem;
  line-height: 1.5;
}

.tps-section__provenance strong {
  margin-inline-start: 0.35rem;
  color: #bad3dc;
  font-weight: 500;
}

.tps-section--inactive .tps-section__layer--tps {
  opacity: 0.28;
  filter: grayscale(0.75);
}

.tps-section--inactive .tps-section__layer--tps path {
  stroke: var(--tps-edge);
  stroke-dasharray: 7 5;
}

@media (max-width: 640px) {
  .tps-section__header {
    flex-direction: column;
  }

  .tps-section svg {
    min-height: 11rem;
  }

  .tps-section__readouts {
    grid-template-columns: 1fr;
  }

  .tps-section__readouts > div + div {
    border-top: 1px solid var(--tps-line);
    border-inline-start: 0;
  }

  .tps-section__inspection {
    grid-template-columns: 1fr;
  }

  .tps-section__inspection-copy {
    border-top: 1px solid var(--tps-line);
    border-inline-start: 0;
    padding-block-start: 0.7rem;
    padding-inline-start: 0;
  }
}

@media (prefers-reduced-motion: reduce) {
  .tps-section__layer,
  .tps-section__layer-buttons button {
    transition: none;
  }
}
</style>
