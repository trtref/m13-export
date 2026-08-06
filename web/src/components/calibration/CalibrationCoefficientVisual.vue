<script setup lang="ts">
import { computed, ref } from 'vue'
import { Activity, Grid3X3 } from 'lucide-vue-next'
import { useI18n } from '@/i18n/useI18n'
import {
  CALIBRATION_AXES,
  formatCalibrationNumber,
  formatSignedCalibrationNumber,
  projectCalibrationVector,
  projectSoftIronMatrix,
  type CalibrationAxisProjection,
  type CalibrationVectorGroupId,
  type SoftIronCellProjection,
} from '@/lib/calibrationVisuals'

interface CalibrationProvenance {
  gyro?: string | null
  accel?: string | null
  mag?: string | null
}

interface Props {
  gyroBias: readonly number[]
  accelBias: readonly number[]
  accelScale: readonly number[]
  magHardIron: readonly number[]
  magSoftIron: readonly (readonly number[])[]
  provenance?: CalibrationProvenance
  selectedInputId?: string | null
}

const props = withDefaults(defineProps<Props>(), {
  provenance: () => ({}),
  selectedInputId: null,
})

const emit = defineEmits<{
  selectInput: [inputId: string]
}>()

const { t } = useI18n()
const hoveredCellKey = ref<string | null>(null)

const groupDefinitions = computed(() => [
  {
    id: 'gyroBias' as const,
    label: t('calibrationVisuals.groups.gyroBias'),
    unit: 'rad/s',
    baseline: 0,
    values: props.gyroBias,
    sensor: 'gyro' as const,
  },
  {
    id: 'accelBias' as const,
    label: t('calibrationVisuals.groups.accelBias'),
    unit: 'm/s²',
    baseline: 0,
    values: props.accelBias,
    sensor: 'accel' as const,
  },
  {
    id: 'accelScale' as const,
    label: t('calibrationVisuals.groups.accelScale'),
    unit: t('calibrationVisuals.dimensionless'),
    baseline: 1,
    values: props.accelScale,
    sensor: 'accel' as const,
  },
  {
    id: 'magHardIron' as const,
    label: t('calibrationVisuals.groups.magHardIron'),
    unit: 'µT',
    baseline: 0,
    values: props.magHardIron,
    sensor: 'mag' as const,
  },
].map((definition) => ({
  ...definition,
  projection: projectCalibrationVector(
    definition.id,
    definition.values,
    definition.baseline,
  ),
})))

const softIron = computed(() => projectSoftIronMatrix(props.magSoftIron))

function axisInputId(groupId: CalibrationVectorGroupId, index: number): string {
  const prefix: Record<CalibrationVectorGroupId, string> = {
    gyroBias: 'cal-gyro',
    accelBias: 'cal-accel-bias',
    accelScale: 'cal-accel-scale',
    magHardIron: 'cal-mag',
  }
  return `${prefix[groupId]}-${index}`
}

function cellInputId(cell: Pick<SoftIronCellProjection, 'row' | 'col'>): string {
  return `cal-mag-soft-${cell.row}-${cell.col}`
}

function scaleDiagonalSymbol(index: number): string {
  const axis = CALIBRATION_AXES[index] ?? 'x'
  return `S${axis}${axis}`
}

function selectAxis(groupId: CalibrationVectorGroupId, axis: CalibrationAxisProjection) {
  emit('selectInput', axisInputId(groupId, axis.index))
}

function selectCell(cell: SoftIronCellProjection) {
  emit('selectInput', cellInputId(cell))
}

function provenanceLabel(sensor: 'gyro' | 'accel' | 'mag'): string {
  const fittedAt = props.provenance?.[sensor]
  return fittedAt
    ? t('calibrationVisuals.provenance.stage63', { fittedAt })
    : t('calibrationVisuals.provenance.operator')
}

function barFillStyle(axis: CalibrationAxisProjection): Record<string, string> {
  if (!axis.finite) return { left: '50%', width: '0%' }
  const magnitude = Math.abs(axis.normalizedDeviation) * 50
  return {
    left: axis.normalizedDeviation < 0 ? `${50 - magnitude}%` : '50%',
    width: `${magnitude}%`,
  }
}

function dotStyle(axis: CalibrationAxisProjection): Record<string, string> {
  const position = axis.finite ? 50 + axis.normalizedDeviation * 50 : 50
  return { left: `${position}%` }
}

function heatmapStyle(cell: SoftIronCellProjection): Record<string, string> {
  const strength = Math.abs(cell.normalizedDeviation)
  if (!cell.finite) return { '--heat-strength': '0' }
  return { '--heat-strength': String(strength) }
}

const selectedAxis = computed(() => {
  for (const group of groupDefinitions.value) {
    const axis = group.projection.axes.find(
      (candidate) => axisInputId(group.id, candidate.index) === props.selectedInputId,
    )
    if (axis) return { group, axis }
  }
  return null
})

const selectedCell = computed(() => softIron.value.cells.find(
  (cell) => cellInputId(cell) === props.selectedInputId,
) ?? null)

const activeCell = computed(() => {
  const key = hoveredCellKey.value ?? selectedCell.value?.key
  return softIron.value.cells.find((cell) => cell.key === key) ?? null
})

function isCellContextActive(cell: SoftIronCellProjection): boolean {
  return activeCell.value?.row === cell.row || activeCell.value?.col === cell.col
}

function isHeaderActive(index: number, dimension: 'row' | 'col'): boolean {
  return activeCell.value?.[dimension] === index
}

function cellByPosition(row: number, col: number): SoftIronCellProjection {
  return softIron.value.cells[row * 3 + col]!
}
</script>

<template>
  <section
    class="cal-visual"
    data-test="calibration-coefficient-visual"
  >
    <header class="cal-visual__header">
      <div>
        <div class="cal-visual__eyebrow">
          <Activity
            :size="13"
            :stroke-width="1.7"
            aria-hidden="true"
          />
          {{ t('calibrationVisuals.liveProjection') }}
        </div>
        <h3>{{ t('calibrationVisuals.title') }}</h3>
        <p>{{ t('calibrationVisuals.subtitle') }}</p>
      </div>
      <span class="cal-visual__truth">{{ t('calibrationVisuals.sameValues') }}</span>
    </header>

    <div class="cal-visual__body">
      <section
        class="axis-console"
        aria-labelledby="cal-axis-console-title"
      >
        <div class="panel-heading">
          <div>
            <h4 id="cal-axis-console-title">
              {{ t('calibrationVisuals.axisTitle') }}
            </h4>
            <p>{{ t('calibrationVisuals.axisHint') }}</p>
          </div>
          <span class="panel-code">XYZ</span>
        </div>

        <div class="axis-groups">
          <article
            v-for="group in groupDefinitions"
            :key="group.id"
            class="axis-group"
            :data-test="`cal-visual-group-${group.id}`"
          >
            <header class="axis-group__header">
              <div>
                <h5>{{ group.label }}</h5>
                <span class="axis-group__baseline">
                  {{ t('calibrationVisuals.baseline') }}
                  <bdi class="mono">{{ formatCalibrationNumber(group.baseline) }} {{ group.unit }}</bdi>
                </span>
              </div>
              <span
                class="provenance-chip"
                :data-test="`cal-provenance-${group.id}`"
              >
                {{ provenanceLabel(group.sensor) }}
              </span>
            </header>

            <div
              class="axis-group__domain"
              dir="ltr"
            >
              <span>−{{ formatCalibrationNumber(group.projection.domain) }}</span>
              <span>0 Δ</span>
              <span>+{{ formatCalibrationNumber(group.projection.domain) }}</span>
            </div>

            <button
              v-for="axis in group.projection.axes"
              :key="axis.axis"
              type="button"
              class="axis-row"
              :class="[
                `axis-row--${axis.sign}`,
                { 'axis-row--selected': selectedInputId === axisInputId(group.id, axis.index) },
              ]"
              :aria-label="t('calibrationVisuals.axisAria', {
                group: group.label,
                axis: axis.axis.toUpperCase(),
                value: formatCalibrationNumber(axis.value),
                unit: group.unit,
              })"
              :aria-pressed="selectedInputId === axisInputId(group.id, axis.index)"
              :data-test="`cal-axis-${group.id}-${axis.axis}`"
              @click="selectAxis(group.id, axis)"
              @keydown.enter.prevent="selectAxis(group.id, axis)"
              @keydown.space.prevent="selectAxis(group.id, axis)"
            >
              <span
                class="axis-symbol"
                dir="ltr"
              >{{ axis.axis.toUpperCase() }}</span>
              <span
                class="axis-track"
                aria-hidden="true"
              >
                <span class="axis-track__zero" />
                <span
                  class="axis-track__fill"
                  :style="barFillStyle(axis)"
                />
                <span
                  class="axis-track__dot"
                  :style="dotStyle(axis)"
                />
              </span>
              <span
                class="axis-value"
                dir="ltr"
              >
                <bdi>{{ formatCalibrationNumber(axis.value) }}</bdi>
                <small
                  v-if="group.id === 'accelScale'"
                  class="axis-value__coefficient"
                >
                  {{ scaleDiagonalSymbol(axis.index) }}
                </small>
                <small>{{ group.unit }}</small>
              </span>
            </button>
          </article>
        </div>

        <aside
          v-if="selectedAxis"
          class="selection-inspector"
          data-test="cal-axis-inspector"
        >
          <span class="inspector-kicker">{{ t('calibrationVisuals.selectedAxis') }}</span>
          <strong>{{ selectedAxis.group.label }} · {{ selectedAxis.axis.axis.toUpperCase() }}</strong>
          <dl>
            <div>
              <dt>{{ t('calibrationVisuals.value') }}</dt><dd dir="ltr">
                {{ formatCalibrationNumber(selectedAxis.axis.value) }} {{ selectedAxis.group.unit }}
              </dd>
            </div>
            <div>
              <dt>{{ t('calibrationVisuals.baseline') }}</dt><dd dir="ltr">
                {{ formatCalibrationNumber(selectedAxis.axis.baseline) }}
              </dd>
            </div>
            <div>
              <dt>{{ t('calibrationVisuals.deviation') }}</dt><dd dir="ltr">
                {{ formatSignedCalibrationNumber(selectedAxis.axis.deviation) }} {{ selectedAxis.group.unit }}
              </dd>
            </div>
            <div><dt>{{ t('calibrationVisuals.source') }}</dt><dd>{{ provenanceLabel(selectedAxis.group.sensor) }}</dd></div>
          </dl>
        </aside>
      </section>

      <section
        class="matrix-console"
        aria-labelledby="cal-matrix-title"
      >
        <div class="panel-heading">
          <div>
            <h4 id="cal-matrix-title">
              {{ t('calibrationVisuals.matrixTitle') }}
            </h4>
            <p>{{ t('calibrationVisuals.matrixHint') }}</p>
          </div>
          <div class="matrix-heading-meta">
            <span
              class="provenance-chip"
              data-test="cal-provenance-softIron"
            >{{ provenanceLabel('mag') }}</span>
            <Grid3X3
              :size="17"
              :stroke-width="1.5"
              aria-hidden="true"
            />
          </div>
        </div>

        <div class="matrix-axis-caption matrix-axis-caption--input">
          {{ t('calibrationVisuals.inputAxis') }} →
        </div>
        <div
          class="heatmap"
          dir="ltr"
          data-test="cal-soft-iron-heatmap"
        >
          <span class="heatmap__corner" />
          <span
            v-for="(axis, col) in CALIBRATION_AXES"
            :key="`col-${axis}`"
            class="heatmap__header"
            :class="{ 'heatmap__header--active': isHeaderActive(col, 'col') }"
            :data-test="`cal-matrix-col-${axis}`"
          >{{ axis.toUpperCase() }}</span>

          <template
            v-for="(axis, row) in CALIBRATION_AXES"
            :key="`row-${axis}`"
          >
            <span
              class="heatmap__header heatmap__header--row"
              :class="{ 'heatmap__header--active': isHeaderActive(row, 'row') }"
              :data-test="`cal-matrix-row-${axis}`"
            >{{ axis.toUpperCase() }}</span>
            <button
              v-for="(_, col) in CALIBRATION_AXES"
              :key="cellByPosition(row, col).key"
              type="button"
              class="heatmap-cell"
              :class="[
                `heatmap-cell--${cellByPosition(row, col).sign}`,
                {
                  'heatmap-cell--context': isCellContextActive(cellByPosition(row, col)),
                  'heatmap-cell--selected': selectedInputId === cellInputId(cellByPosition(row, col)),
                },
              ]"
              :style="heatmapStyle(cellByPosition(row, col))"
              :aria-label="t('calibrationVisuals.cellAria', {
                name: cellByPosition(row, col).key,
                value: formatCalibrationNumber(cellByPosition(row, col).value),
              })"
              :aria-pressed="selectedInputId === cellInputId(cellByPosition(row, col))"
              :data-test="`cal-cell-${cellByPosition(row, col).key}`"
              @mouseenter="hoveredCellKey = cellByPosition(row, col).key"
              @mouseleave="hoveredCellKey = null"
              @focus="hoveredCellKey = cellByPosition(row, col).key"
              @blur="hoveredCellKey = null"
              @click="selectCell(cellByPosition(row, col))"
              @keydown.enter.prevent="selectCell(cellByPosition(row, col))"
              @keydown.space.prevent="selectCell(cellByPosition(row, col))"
            >
              <span>{{ cellByPosition(row, col).key }}</span>
              <strong>{{ formatCalibrationNumber(cellByPosition(row, col).value) }}</strong>
            </button>
          </template>
        </div>
        <div class="matrix-axis-caption matrix-axis-caption--output">
          ↓ {{ t('calibrationVisuals.outputAxis') }}
        </div>

        <div
          class="heat-legend"
          dir="ltr"
          data-test="cal-soft-iron-legend"
        >
          <span class="heat-legend__negative">−{{ formatCalibrationNumber(softIron.domain) }}</span>
          <span class="heat-legend__zero">0 Δ</span>
          <span class="heat-legend__positive">+{{ formatCalibrationNumber(softIron.domain) }}</span>
        </div>

        <div
          v-if="softIron.diagnostics"
          class="diagnostics"
          data-test="cal-soft-iron-diagnostics"
        >
          <div>
            <span>{{ t('calibrationVisuals.determinant') }}</span>
            <strong dir="ltr">{{ formatCalibrationNumber(softIron.diagnostics.determinant) }}</strong>
          </div>
          <div>
            <span>{{ t('calibrationVisuals.maxCoupling') }}</span>
            <strong dir="ltr">{{ formatCalibrationNumber(softIron.diagnostics.maxAbsOffDiagonal) }}</strong>
          </div>
          <p>{{ t('calibrationVisuals.displayOnly') }}</p>
        </div>
        <p
          v-else
          class="invalid-diagnostic"
          data-test="cal-soft-iron-invalid"
        >
          {{ t('calibrationVisuals.invalidMatrix') }}
        </p>

        <aside
          v-if="selectedCell"
          class="selection-inspector"
          data-test="cal-cell-inspector"
        >
          <span class="inspector-kicker">{{ t('calibrationVisuals.selectedCell') }}</span>
          <strong dir="ltr">{{ selectedCell.key }}</strong>
          <dl>
            <div>
              <dt>{{ t('calibrationVisuals.outputAxis') }}</dt><dd dir="ltr">
                {{ selectedCell.outputAxis.toUpperCase() }}
              </dd>
            </div>
            <div>
              <dt>{{ t('calibrationVisuals.inputAxis') }}</dt><dd dir="ltr">
                {{ selectedCell.inputAxis.toUpperCase() }}
              </dd>
            </div>
            <div>
              <dt>{{ t('calibrationVisuals.value') }}</dt><dd dir="ltr">
                {{ formatCalibrationNumber(selectedCell.value) }}
              </dd>
            </div>
            <div>
              <dt>{{ t('calibrationVisuals.identityBaseline') }}</dt><dd dir="ltr">
                {{ formatCalibrationNumber(selectedCell.baseline) }}
              </dd>
            </div>
            <div>
              <dt>{{ t('calibrationVisuals.deviation') }}</dt><dd dir="ltr">
                {{ formatSignedCalibrationNumber(selectedCell.deviation) }}
              </dd>
            </div>
            <div><dt>{{ t('calibrationVisuals.source') }}</dt><dd>{{ provenanceLabel('mag') }}</dd></div>
          </dl>
        </aside>
      </section>
    </div>
  </section>
</template>

<style scoped>
.cal-visual {
  min-width: 0;
  overflow: hidden;
  border: 1px solid rgb(42 53 60 / 0.95);
  border-radius: 0.45rem;
  background-color: rgb(10 15 18 / 0.92);
  color: var(--color-text-primary, #e7edf0);
  box-shadow: inset 0 1px 0 rgb(255 255 255 / 0.025);
}

.cal-visual__header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 1rem;
  padding: 1rem 1.1rem;
  border-bottom: 1px solid rgb(42 53 60 / 0.85);
  box-shadow: inset 0 -1px rgb(36 47 54 / 0.18);
}

.cal-visual__eyebrow,
.panel-code,
.provenance-chip,
.inspector-kicker,
.cal-visual__truth {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.64rem;
  letter-spacing: 0.09em;
  text-transform: uppercase;
}

.cal-visual__eyebrow { display: flex; align-items: center; gap: 0.35rem; color: #55d8f5; }
.cal-visual h3 { margin-top: 0.32rem; font-family: var(--font-display); font-size: 1rem; font-weight: 500; }
.cal-visual__header p, .panel-heading p { margin-top: 0.2rem; max-width: 50rem; color: #84939b; font-size: 0.72rem; line-height: 1.5; }
.cal-visual__truth { flex: none; max-width: 13rem; border-left: 2px solid #55d8f5; padding: 0.35rem 0.5rem; color: #a5b3ba; line-height: 1.45; }

.cal-visual__body { display: grid; grid-template-columns: minmax(0, 1.12fr) minmax(19rem, 0.88fr); }
.axis-console, .matrix-console { min-width: 0; padding: 1rem; }
.matrix-console { border-left: 1px solid rgb(42 53 60 / 0.85); }
.panel-heading { display: flex; align-items: flex-start; justify-content: space-between; gap: 1rem; margin-bottom: 0.85rem; }
.panel-heading h4 { font-family: var(--font-display); font-size: 0.82rem; font-weight: 500; }
.panel-heading > svg, .panel-code { color: #55d8f5; }
.matrix-heading-meta { display: flex; align-items: flex-start; gap: 0.55rem; color: #55d8f5; }

.axis-groups { display: grid; gap: 0.65rem; grid-template-columns: repeat(2, minmax(0, 1fr)); }
.axis-group { min-width: 0; border: 1px solid rgb(42 53 60 / 0.8); background: rgb(15 22 26 / 0.72); }
.axis-group__header { display: flex; justify-content: space-between; gap: 0.5rem; padding: 0.62rem 0.68rem 0.5rem; border-bottom: 1px solid rgb(42 53 60 / 0.65); }
.axis-group__header h5 { font-size: 0.72rem; font-weight: 600; }
.axis-group__baseline { display: block; margin-top: 0.14rem; color: #718189; font-size: 0.58rem; }
.mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; color: #9eabb1; }
.provenance-chip { align-self: flex-start; max-width: 9rem; overflow-wrap: anywhere; color: #6fd5e9; font-size: 0.52rem; line-height: 1.35; text-align: end; }
.axis-group__domain { display: flex; justify-content: space-between; padding: 0.35rem 0.68rem 0.18rem; color: #5e6f77; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.48rem; }

.axis-row { width: 100%; display: grid; grid-template-columns: 1.35rem minmax(3.5rem, 1fr) minmax(5rem, auto); align-items: center; gap: 0.48rem; padding: 0.42rem 0.68rem; border-top: 1px solid rgb(42 53 60 / 0.38); text-align: start; transition: background-color 120ms ease, box-shadow 120ms ease; }
.axis-row:hover { background: rgb(85 216 245 / 0.055); }
.axis-row:focus-visible, .heatmap-cell:focus-visible { outline: 2px solid #72e0f6; outline-offset: -2px; }
.axis-row--selected { background: rgb(85 216 245 / 0.09); box-shadow: inset 2px 0 #55d8f5; }
.axis-symbol { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.67rem; color: #dce7eb; }
.axis-track { position: relative; display: block; height: 0.5rem; background: #151f24; border: 1px solid #27343b; }
.axis-track__zero { position: absolute; left: 50%; top: -0.16rem; width: 1px; height: 0.7rem; background: #7a8990; }
.axis-track__fill { position: absolute; top: 1px; height: calc(100% - 2px); background: #55d8f5; }
.axis-track__dot { position: absolute; top: 50%; width: 0.38rem; height: 0.38rem; border: 1px solid #0b1114; border-radius: 50%; background: #55d8f5; transform: translate(-50%, -50%); }
.axis-row--negative .axis-track__fill, .axis-row--negative .axis-track__dot { background: #3b82f6; }
.axis-row--positive .axis-track__fill, .axis-row--positive .axis-track__dot { background: #f59e0b; }
.axis-row--zero .axis-track__dot { background: #9aa8af; }
.axis-row--invalid .axis-track { border-color: #9a4f4f; background: #27191b; }
.axis-row--invalid .axis-track__dot { display: none; }
.axis-value { justify-self: end; color: #d8e2e6; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.62rem; white-space: nowrap; }
.axis-value small { margin-inline-start: 0.25rem; color: #6f8088; font-size: 0.5rem; }
.axis-value .axis-value__coefficient { color: #75cfe2; }

.selection-inspector { margin-top: 0.75rem; border: 1px solid rgb(85 216 245 / 0.28); border-left: 2px solid #55d8f5; padding: 0.65rem 0.75rem; background: rgb(85 216 245 / 0.035); }
.selection-inspector > strong { display: block; margin-top: 0.18rem; font-size: 0.72rem; }
.inspector-kicker { color: #55d8f5; font-size: 0.52rem; }
.selection-inspector dl { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0.42rem 0.8rem; margin-top: 0.55rem; }
.selection-inspector dl > div { min-width: 0; }
.selection-inspector dt { color: #6f8088; font-size: 0.55rem; }
.selection-inspector dd { overflow-wrap: anywhere; color: #cdd8dd; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.61rem; }

.matrix-axis-caption { color: #708088; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.54rem; letter-spacing: 0.06em; text-transform: uppercase; }
.matrix-axis-caption--input { margin: 0 0 0.25rem 2.2rem; }
.matrix-axis-caption--output { margin-top: 0.3rem; }
.heatmap { display: grid; grid-template-columns: 1.7rem repeat(3, minmax(0, 1fr)); gap: 0.35rem; width: 100%; }
.heatmap__corner { min-width: 0; }
.heatmap__header { display: flex; align-items: center; justify-content: center; min-width: 0; height: 1.45rem; color: #75858d; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.62rem; }
.heatmap__header--active { color: #55d8f5; background: rgb(85 216 245 / 0.07); }
.heatmap-cell { position: relative; min-width: 0; aspect-ratio: 1.28; display: flex; flex-direction: column; align-items: flex-start; justify-content: space-between; padding: 0.48rem; border: 1px solid #2a373e; background: #182126; color: #c8d3d8; text-align: start; transition: border-color 120ms ease, filter 120ms ease, transform 120ms ease; }
.heatmap-cell span { color: #9caab0; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.54rem; }
.heatmap-cell strong { max-width: 100%; overflow: hidden; text-overflow: ellipsis; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: clamp(0.6rem, 1.15vw, 0.75rem); font-weight: 500; }
.heatmap-cell--negative { background-color: rgb(37 99 235 / calc(0.12 + var(--heat-strength) * 0.58)); }
.heatmap-cell--positive { background-color: rgb(245 158 11 / calc(0.12 + var(--heat-strength) * 0.58)); }
.heatmap-cell--zero { background-color: #1a2429; }
.heatmap-cell--invalid { background: #27191b; border-color: #914b4b; }
.heatmap-cell--context { border-color: rgb(85 216 245 / 0.58); filter: brightness(1.13); }
.heatmap-cell--selected { border-color: #72e0f6; box-shadow: inset 0 0 0 1px #72e0f6; transform: translateY(-1px); }

.heat-legend { display: grid; grid-template-columns: repeat(3, 1fr); margin-top: 0.75rem; border: 1px solid #29363d; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.53rem; text-align: center; }
.heat-legend span { padding: 0.36rem; }
.heat-legend__negative { background: rgb(37 99 235 / 0.38); color: #c9dcff; }
.heat-legend__zero { background: #1a2429; color: #a6b2b7; }
.heat-legend__positive { background: rgb(245 158 11 / 0.38); color: #ffe0a3; }
.diagnostics { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0.45rem; margin-top: 0.7rem; }
.diagnostics > div { border-top: 1px solid #29363d; padding-top: 0.48rem; }
.diagnostics span { display: block; color: #718189; font-size: 0.56rem; }
.diagnostics strong { display: block; margin-top: 0.12rem; color: #d5dfe3; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.7rem; }
.diagnostics p { grid-column: 1 / -1; color: #819098; font-size: 0.55rem; }
.invalid-diagnostic { margin-top: 0.7rem; border-left: 2px solid #b55e5e; padding: 0.42rem 0.55rem; color: #d58f8f; font-size: 0.6rem; }

@media (max-width: 900px) {
  .cal-visual__body { grid-template-columns: minmax(0, 1fr); }
  .matrix-console { border-top: 1px solid rgb(42 53 60 / 0.85); border-left: 0; }
}

@media (max-width: 560px) {
  .cal-visual__header { display: block; padding: 0.85rem; }
  .cal-visual__truth { display: block; max-width: none; margin-top: 0.7rem; }
  .axis-console, .matrix-console { padding: 0.75rem; }
  .axis-groups { grid-template-columns: minmax(0, 1fr); }
  .axis-row { grid-template-columns: 1.2rem minmax(3rem, 1fr) minmax(4.4rem, auto); padding-inline: 0.55rem; }
  .heatmap { gap: 0.25rem; grid-template-columns: 1.35rem repeat(3, minmax(0, 1fr)); }
  .heatmap-cell { padding: 0.36rem; aspect-ratio: 1.05; }
  .selection-inspector dl { grid-template-columns: minmax(0, 1fr); }
}

@media (prefers-reduced-motion: reduce) {
  .axis-row, .heatmap-cell { transition: none; }
}
</style>
