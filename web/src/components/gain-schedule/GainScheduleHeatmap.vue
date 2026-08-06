<script setup lang="ts">
/**
 * GainScheduleHeatmap — J-GS.3.2 (GAIN_SCHEDULING_PLAN.md Phase 3).
 *
 * Plain-SVG 2-D heatmap of a (Mach × altitude) gain table. Each cell
 * paints the magnitude of the gains at one anchor (e.g. ‖K‖_F for LQR,
 * k_a for three-loop, ‖A_K‖ for H∞) on a blue→red linear scale. Cells
 * are click + keyboard activatable so the Page 3.4b host can open a
 * <GainCellEditor> on selection.
 *
 * Anchor decorations (deliberately surfaced — Rule #38 honesty):
 *   * `modified` cells carry a 4 px amber dot in the top-right corner.
 *   * `design_error` cells paint a grey background + red X glyph so a
 *     failed anchor (e.g. DARE non-convergence on a canard) NEVER
 *     looks like a low-gain success (Rule #38 + Rule #13 fail-loud).
 *
 * Rule compliance highlights:
 *   * #21 portability / #25 self-doc — every prop carries a unit suffix
 *     (`altitudeAxisM`, `mach`, `altitude_m`) and width/height defaults
 *     match the wizard mount point.
 *   * #28 type safety — no `any`; cell shape is a private exported
 *     interface so the host store can satisfy the contract precisely.
 *   * #29 / #31 (cat 9) — keyboard activation (Enter/Space) emits the
 *     same `cell-click` event as a mouse click so the heatmap is fully
 *     usable without a pointer device.
 *   * #36 — `magnitude` paints from the data the caller passes in; the
 *     component does not fabricate values when cells are missing — it
 *     simply omits them and renders the empty grid background.
 *   * No external dependencies (no D3) — `web/package.json` does NOT
 *     list d3, and modern Vue 3 + plain SVG is sufficient for a
 *     deterministic 5×4 (or larger) grid. The plan explicitly authorises
 *     this fallback ("No D3 dependency unless already in package.json").
 *
 * @req SR-DSN-GAIN-SCHEDULE-UI-001 Rule #25 Rule #28 Rule #29 Rule #31 Rule #38
 */
import { computed } from 'vue'
import { useI18n } from '@/i18n/useI18n'

const { t } = useI18n()

/**
 * One anchor cell projected onto the (i_mach, i_alt) integer grid.
 * The component renders one `<rect>` per HeatmapCell; missing cells
 * (any (i_mach, i_alt) tuple absent from `cells`) simply do not paint.
 */
export interface HeatmapCell {
  /** Column index into `machAxis` (0-based). */
  i_mach: number
  /** Row index into `altitudeAxisM` (0-based). */
  i_alt: number
  /** Mach number this cell was designed at (for aria-labels). */
  mach: number
  /** Altitude in metres this cell was designed at (for aria-labels). */
  altitude_m: number
  /**
   * Scalar magnitude that drives the colour scale. The host is free
   * to pick the metric — ‖K‖_F for LQR, k_a for three-loop, ‖A_K‖ for
   * H∞ — as long as the value is finite (NaN/Inf cells should be
   * passed in with `design_error` set instead).
   */
  magnitude: number
  /** Sandbox-only flag — paints an amber dot in the corner. */
  modified?: boolean
  /**
   * Non-empty string ⇒ the anchor design failed (e.g. DARE did not
   * converge). The cell paints grey + a red X glyph so the operator
   * never reads a failed anchor as "low gain" (Rule #38).
   */
  design_error?: string | null
}

interface Props {
  cells: readonly HeatmapCell[]
  machAxis: readonly number[]
  altitudeAxisM: readonly number[]
  selectedCell?: { i_mach: number; i_alt: number } | null
  /** SVG canvas width in px (default = wizard mount point). */
  width?: number
  /** SVG canvas height in px (default = wizard mount point). */
  height?: number
}

const props = withDefaults(defineProps<Props>(), {
  width: 600,
  height: 400,
  selectedCell: null,
})

const emit = defineEmits<{
  (e: 'cell-click', cell: HeatmapCell): void
  (e: 'cell-keyup', cell: HeatmapCell, key: string): void
}>()

// ── Layout ──────────────────────────────────────────────────────────
//
// Plain SVG box model: outer dimensions come from props, inner plot
// area is the box minus a margin that leaves room for the axis tick
// labels (Mach on the bottom, altitude on the left).

const margin = { top: 30, right: 60, bottom: 50, left: 80 } as const
const innerW = computed(() => props.width - margin.left - margin.right)
const innerH = computed(() => props.height - margin.top - margin.bottom)
const cellW = computed(() =>
  props.machAxis.length > 0 ? innerW.value / props.machAxis.length : 0,
)
const cellH = computed(() =>
  props.altitudeAxisM.length > 0 ? innerH.value / props.altitudeAxisM.length : 0,
)

// ── Colour scale ────────────────────────────────────────────────────
//
// Linear blue→red HSL ramp over [min, max] of the finite magnitudes
// (cells with `design_error` are excluded from the range computation
// because they paint their own grey colour). `magRange.max === min`
// (e.g. all-equal grid) collapses to a single mid-blue tone — the
// caller is asking us to paint a uniform field; we do, without
// dividing by zero.

const magRange = computed(() => {
  const mags: number[] = []
  for (const c of props.cells) {
    if (!c.design_error && Number.isFinite(c.magnitude)) {
      mags.push(c.magnitude)
    }
  }
  if (mags.length === 0) return { min: 0, max: 1 }
  return { min: Math.min(...mags), max: Math.max(...mags) }
})

function colorFor(cell: HeatmapCell): string {
  if (cell.design_error) return '#444444' // grey = failed design
  const { min, max } = magRange.value
  if (max === min) return 'hsl(220, 60%, 50%)'
  const t = Math.max(0, Math.min(1, (cell.magnitude - min) / (max - min)))
  const hue = 220 - t * 160 // 220 = blue, 60 = red
  return `hsl(${hue}, 70%, 50%)`
}

// ── Grid placement ──────────────────────────────────────────────────
//
// X grows with i_mach; Y is INVERTED so the highest altitude sits at
// the top of the canvas (the way pilots / flight engineers expect to
// see altitude axes).

function cellX(i_mach: number): number {
  return margin.left + i_mach * cellW.value
}
function cellY(i_alt: number): number {
  return margin.top + (props.altitudeAxisM.length - 1 - i_alt) * cellH.value
}

// ── Event handlers ──────────────────────────────────────────────────

function onCellClick(cell: HeatmapCell): void {
  emit('cell-click', cell)
}

function onCellKey(cell: HeatmapCell, event: KeyboardEvent): void {
  // Enter + Space = activate (W3C WAI-ARIA gridcell pattern).
  if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault()
    emit('cell-click', cell)
    return
  }
  // All other keys (arrow nav, Escape, ...) propagate so the host
  // page can manage roving focus across the grid without us locking
  // the keymap into this component.
  emit('cell-keyup', cell, event.key)
}

function isSelected(cell: HeatmapCell): boolean {
  return (
    props.selectedCell !== null &&
    props.selectedCell.i_mach === cell.i_mach &&
    props.selectedCell.i_alt === cell.i_alt
  )
}

// ── Aria + label helpers ────────────────────────────────────────────

function cellAriaLabel(cell: HeatmapCell): string {
  const parts: string[] = [
    `Mach ${cell.mach.toFixed(2)}`,
    t('gainHeatmap.altitude', { m: cell.altitude_m.toFixed(0) }),
    t('gainHeatmap.magnitude', { v: cell.magnitude.toFixed(3) }),
  ]
  if (cell.modified) parts.push(t('gainHeatmap.modified'))
  if (cell.design_error) parts.push(t('gainHeatmap.designFailed', { error: cell.design_error }))
  return parts.join(', ')
}

const modifiedCells = computed(() =>
  props.cells.filter((c) => c.modified === true),
)
const errorCells = computed(() =>
  props.cells.filter((c) => typeof c.design_error === 'string' && c.design_error.length > 0),
)
</script>

<template>
  <svg
    :width="props.width"
    :height="props.height"
    role="img"
    :aria-label="t('gainHeatmap.heatmapAria', { mach: machAxis.length, alt: altitudeAxisM.length })"
    class="gain-schedule-heatmap"
    data-testid="gain-schedule-heatmap"
  >
    <!-- Title -->
    <text
      :x="props.width / 2"
      :y="15"
      text-anchor="middle"
      class="heatmap-title"
      data-testid="heatmap-title"
    >
      {{ t('gainHeatmap.header') }} ({{ machAxis.length }} × {{ altitudeAxisM.length }})
    </text>

    <!-- Cells -->
    <g class="cells" data-testid="heatmap-cells">
      <rect
        v-for="cell in cells"
        :key="`cell-${cell.i_mach}-${cell.i_alt}`"
        :x="cellX(cell.i_mach)"
        :y="cellY(cell.i_alt)"
        :width="cellW"
        :height="cellH"
        :fill="colorFor(cell)"
        :stroke="isSelected(cell) ? '#ffffff' : '#222222'"
        :stroke-width="isSelected(cell) ? 3 : 1"
        tabindex="0"
        role="gridcell"
        :aria-label="cellAriaLabel(cell)"
        :data-testid="`heatmap-cell-${cell.i_mach}-${cell.i_alt}`"
        :data-modified="cell.modified ? 'true' : null"
        :data-design-error="cell.design_error || null"
        @click="onCellClick(cell)"
        @keydown="(e) => onCellKey(cell, e as KeyboardEvent)"
      />

      <!--
        Modified indicator — 4 px amber dot in the top-right corner.
        Rendered on a separate pass so it always paints on top of the
        cell rect (SVG paints in source order). The dot is aria-hidden
        because the parent cell's aria-label already carries the
        "modified from baseline" suffix; we don't want screen readers
        to announce the dot twice.
      -->
      <circle
        v-for="cell in modifiedCells"
        :key="`mod-${cell.i_mach}-${cell.i_alt}`"
        :cx="cellX(cell.i_mach) + cellW - 6"
        :cy="cellY(cell.i_alt) + 6"
        r="4"
        fill="#fbbf24"
        stroke="#000000"
        stroke-width="1"
        aria-hidden="true"
        :data-testid="`heatmap-modified-${cell.i_mach}-${cell.i_alt}`"
      />

      <!--
        Design-error indicator — red X glyph in the cell centre. Rule
        #38: a failed anchor MUST be visually distinct from a low-gain
        success. The aria-label on the parent <rect> already calls out
        "design failed: <reason>" so this glyph is aria-hidden to avoid
        announcing the visual decoration twice.
      -->
      <text
        v-for="cell in errorCells"
        :key="`err-${cell.i_mach}-${cell.i_alt}`"
        :x="cellX(cell.i_mach) + cellW / 2"
        :y="cellY(cell.i_alt) + cellH / 2 + 5"
        text-anchor="middle"
        class="heatmap-error-glyph"
        aria-hidden="true"
        :data-testid="`heatmap-design-error-${cell.i_mach}-${cell.i_alt}`"
      >
        ×
      </text>
    </g>

    <!-- Mach axis (bottom) -->
    <g class="axis-mach" data-testid="heatmap-axis-mach">
      <text
        v-for="(m, i) in machAxis"
        :key="`m-tick-${i}`"
        :x="cellX(i) + cellW / 2"
        :y="margin.top + innerH + 20"
        text-anchor="middle"
        class="heatmap-tick-label"
      >
        {{ m.toFixed(1) }}
      </text>
      <text
        :x="margin.left + innerW / 2"
        :y="margin.top + innerH + 40"
        text-anchor="middle"
        class="heatmap-axis-label"
      >
        Mach
      </text>
    </g>

    <!-- Altitude axis (left) -->
    <g class="axis-alt" data-testid="heatmap-axis-altitude">
      <text
        v-for="(a, i) in altitudeAxisM"
        :key="`a-tick-${i}`"
        :x="margin.left - 8"
        :y="cellY(i) + cellH / 2 + 4"
        text-anchor="end"
        class="heatmap-tick-label"
      >
        {{ (a / 1000).toFixed(1) }}
      </text>
      <text
        :x="20"
        :y="margin.top + innerH / 2"
        :transform="`rotate(-90, 20, ${margin.top + innerH / 2})`"
        text-anchor="middle"
        class="heatmap-axis-label"
      >
        Altitude (km)
      </text>
    </g>
  </svg>
</template>

<style scoped>
.gain-schedule-heatmap {
  /* `currentColor` lets the surrounding text-foreground utility class
     (e.g. `text-text-secondary`) drive the axis labels so the heatmap
     adapts to the wizard's light/dark theme tokens. */
  color: var(--color-text-secondary, #cbd5e1);
}

.heatmap-title {
  font-size: 14px;
  font-weight: 600;
  fill: currentColor;
}

.heatmap-tick-label {
  font-size: 11px;
  fill: currentColor;
}

.heatmap-axis-label {
  font-size: 12px;
  font-weight: 600;
  fill: currentColor;
}

.heatmap-error-glyph {
  font-size: 20px;
  font-weight: 700;
  fill: #dc2626;
}

.cells rect {
  cursor: pointer;
  transition:
    stroke 0.1s ease,
    stroke-width 0.1s ease;
}
.cells rect:hover {
  stroke: #ffffff;
  stroke-width: 2;
}
.cells rect:focus {
  outline: none;
  stroke: #fbbf24;
  stroke-width: 3;
}
</style>
