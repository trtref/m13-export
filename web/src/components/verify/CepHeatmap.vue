<script setup lang="ts">
/**
 * Fleet radial-miss heatmap — Phase 11.5 J-11.5.4.
 *
 * Renders a (rocket × mode × altitude × range) P90 heatmap fed by the live stream
 * from ``useBatchRunWebSocket``. Cells that haven't reported yet are
 * rendered as empty placeholders so the grid layout stays stable while
 * the run progresses.
 *
 * Color scale (terminal-strike convention):
 *   ≤ ¼ gate     → emerald   (high accuracy)
 *   ≤ gate       → amber     (within budget but tight)
 *   > gate       → red       (failed)
 *   no data yet  → graphite  (queued)
 *
 * The heatmap is intentionally SVG-free — pure CSS grid + Tailwind so
 * the component has zero runtime cost beyond Vue's reactivity. Real
 * 14-rocket × 5-mode grids fit comfortably without virtualisation.
 */
import { computed } from 'vue'
import type { BatchCellResult } from '@/api/batch'

interface Props {
  /** Ordered list of rocket ids — defines row order. */
  rocketIds: readonly string[]
  /** Ordered list of mode names — defines column order. */
  modes: readonly string[]
  /** Mandatory mission-envelope fractions — defines the range columns. */
  rangeFractions?: readonly number[]
  /** Ordered ground-site MSL or air-release AGL altitudes. */
  launchAltitudes?: readonly number[]
  /** Cells received so far (live stream). */
  cells: readonly BatchCellResult[]
  /** Pass/fail threshold for the heatmap colour scale (m). */
  cepMaxM: number
}

const props = defineProps<Props>()

interface CellEntry {
  rocketId: string
  mode: string
  launchAltitudeM: number
  rangeFraction: number
  cell: BatchCellResult | null
}

const effectiveRangeFractions = computed(() =>
  props.rangeFractions?.length ? props.rangeFractions : [1],
)
const effectiveLaunchAltitudes = computed(() => {
  if (props.launchAltitudes?.length) return [...props.launchAltitudes]
  const observed = props.cells
    .map((cell) => cell.launch_altitude_m)
    .filter((value): value is number => value !== null && value !== undefined)
  return [...new Set(observed)].sort((a, b) => a - b)
})
const siteByAltitude = computed(() => {
  const sites = new Map<number, string>()
  for (const cell of props.cells) {
    if (
      cell.launch_altitude_m !== null &&
      cell.launch_altitude_m !== undefined &&
      cell.launch_site_id
    ) {
      sites.set(cell.launch_altitude_m, cell.launch_site_id)
    }
  }
  return sites
})
const altitudeKindByAltitude = computed(() => {
  const kinds = new Map<number, BatchCellResult['launch_altitude_kind']>()
  for (const cell of props.cells) {
    if (cell.launch_altitude_m !== null && cell.launch_altitude_m !== undefined) {
      kinds.set(cell.launch_altitude_m, cell.launch_altitude_kind)
    }
  }
  return kinds
})

function altitudeLabel(altitudeM: number): string {
  return altitudeKindByAltitude.value.get(altitudeM) === 'air_release_agl'
    ? `${altitudeM.toFixed(0)} m AGL release`
    : `${altitudeM.toFixed(0)} m MSL`
}

function cellKey(
  rocketId: string,
  mode: string,
  launchAltitudeM: number,
  fraction: number,
): string {
  return `${rocketId}::${mode}::${launchAltitudeM}::${fraction}`
}

/** Build a lookup keyed by rocket/mode/range fraction for O(1) access. */
const cellMap = computed<Map<string, BatchCellResult>>(() => {
  const m = new Map<string, BatchCellResult>()
  for (const c of props.cells) {
    if (c.launch_altitude_m !== null && c.launch_altitude_m !== undefined) {
      m.set(
        cellKey(
          c.rocket_id,
          c.mode,
          c.launch_altitude_m,
          c.range_fraction ?? 1,
        ),
        c,
      )
    }
  }
  return m
})

/** Row-major rocket × mode × range grid in harness order. */
const grid = computed<CellEntry[]>(() => {
  const out: CellEntry[] = []
  for (const rocketId of props.rocketIds) {
    for (const mode of props.modes) {
      for (const launchAltitudeM of effectiveLaunchAltitudes.value) {
        for (const rangeFraction of effectiveRangeFractions.value) {
          out.push({
            rocketId,
            mode,
            launchAltitudeM,
            rangeFraction,
            cell:
              cellMap.value.get(
                cellKey(rocketId, mode, launchAltitudeM, rangeFraction),
              ) ?? null,
          })
        }
      }
    }
  }
  return out
})

const completed = computed(
  () => grid.value.filter((g) => g.cell !== null).length,
)
const total = computed(() => grid.value.length)

function bandClass(cell: BatchCellResult | null): string {
  if (!cell) return 'bg-graphite-surface/40 border-line/40'
  if (!cell.passed) return 'bg-red-500/20 border-red-500/60 text-red-200'
  const p90 = cell.radial_miss_p90_m ?? cell.cep_90_m
  if (p90 === null) return 'bg-red-500/20 border-red-500/60 text-red-200'
  if (p90 <= props.cepMaxM * 0.25) {
    return 'bg-emerald-500/20 border-emerald-500/60 text-emerald-200'
  }
  return 'bg-amber-500/15 border-amber-500/50 text-amber-200'
}

function fmtCep(cell: BatchCellResult | null): string {
  if (!cell) return '—'
  const p90 = cell.radial_miss_p90_m ?? cell.cep_90_m
  return p90 === null ? '—' : `${p90.toFixed(1)} m`
}

function fmtSucc(cell: BatchCellResult | null): string {
  if (!cell) return ''
  return `${(cell.success_rate * 100).toFixed(0)}%`
}

function fmtTarget(cell: BatchCellResult | null, fraction: number): string {
  return cell?.target_range_m === null || cell?.target_range_m === undefined
    ? `${(fraction * 100).toFixed(0)}% envelope`
    : `${cell.target_range_m.toFixed(0)} m`
}

const gridTemplateCols = computed(() => {
  // First column is the rocket-id label; the remaining N are mode cells.
  const columns =
    props.modes.length *
    effectiveLaunchAltitudes.value.length *
    effectiveRangeFractions.value.length
  return `minmax(140px, 1fr) repeat(${columns}, minmax(96px, 1fr))`
})
</script>

<template>
  <div class="space-y-3" data-testid="cep-heatmap">
    <div class="flex items-baseline justify-between">
      <span class="text-2xs text-text-muted"> Radial miss P90 matrix </span>
      <span class="font-mono text-3xs text-text-muted tabular-nums">
        {{ completed }}/{{ total }} cells
      </span>
    </div>

    <div
      class="grid gap-1.5 text-xs"
      :style="{ gridTemplateColumns: gridTemplateCols }"
      role="grid"
      :aria-label="`Radial miss P90 matrix, ${rocketIds.length} rockets by ${modes.length} modes by ${effectiveLaunchAltitudes.length} launch altitudes by ${effectiveRangeFractions.length} target ranges`"
    >
      <!-- Header row: blank corner + mode labels -->
      <div class="text-2xs text-text-muted px-2 py-1">Rocket \ Mode</div>
      <template v-for="mode in modes" :key="`hdr-${mode}`">
        <template
          v-for="launchAltitude in effectiveLaunchAltitudes"
          :key="`hdr-${mode}-${launchAltitude}`"
        >
          <div
            v-for="fraction in effectiveRangeFractions"
            :key="`hdr-${mode}-${launchAltitude}-${fraction}`"
            class="text-2xs text-text-muted px-2 py-1 text-center"
          >
            {{ siteByAltitude.get(launchAltitude) ?? 'site' }} ·
            {{ altitudeLabel(launchAltitude) }} ·
            {{ (fraction * 100).toFixed(0) }}%
          </div>
        </template>
      </template>

      <!-- Body rows -->
      <template v-for="rocketId in rocketIds" :key="`row-${rocketId}`">
        <div
          class="font-mono text-2xs text-text-secondary px-2 py-2 truncate"
          :title="rocketId"
        >
          {{ rocketId }}
        </div>
        <template v-for="mode in modes" :key="`mode-${rocketId}-${mode}`">
          <template
            v-for="launchAltitude in effectiveLaunchAltitudes"
            :key="`alt-${rocketId}-${mode}-${launchAltitude}`"
          >
            <div
              v-for="fraction in effectiveRangeFractions"
              :key="`cell-${rocketId}-${mode}-${launchAltitude}-${fraction}`"
              class="rounded border px-2 py-2 transition-colors duration-300 ease-out"
              :class="bandClass(cellMap.get(cellKey(rocketId, mode, launchAltitude, fraction)) ?? null)"
              :data-testid="`heatmap-cell-${rocketId}-${mode}-${launchAltitude}-${fraction}`"
              role="gridcell"
            >
            <div class="font-display text-sm tabular-nums leading-tight">
              {{
                fmtCep(cellMap.get(cellKey(rocketId, mode, launchAltitude, fraction)) ?? null)
              }}
            </div>
            <div
              class="font-mono text-3xs text-text-muted tabular-nums leading-tight"
            >
              {{
                fmtSucc(cellMap.get(cellKey(rocketId, mode, launchAltitude, fraction)) ?? null)
              }}
              ·
              {{
                fmtTarget(
                  cellMap.get(cellKey(rocketId, mode, launchAltitude, fraction)) ?? null,
                  fraction,
                )
              }}
            </div>
            </div>
          </template>
        </template>
      </template>
    </div>

    <!-- Legend -->
    <div
      class="flex items-center gap-4 pt-2 text-3xs font-mono text-text-muted"
    >
      <span class="inline-flex items-center gap-1.5">
        <span
          class="inline-block h-2 w-3 rounded-sm bg-emerald-500/40 border border-emerald-500/60"
        />
        ≤ {{ (cepMaxM * 0.25).toFixed(1) }} m
      </span>
      <span class="inline-flex items-center gap-1.5">
        <span
          class="inline-block h-2 w-3 rounded-sm bg-amber-500/40 border border-amber-500/50"
        />
        ≤ {{ cepMaxM.toFixed(1) }} m
      </span>
      <span class="inline-flex items-center gap-1.5">
        <span
          class="inline-block h-2 w-3 rounded-sm bg-red-500/40 border border-red-500/60"
        />
        > {{ cepMaxM.toFixed(1) }} m
      </span>
      <span class="inline-flex items-center gap-1.5">
        <span
          class="inline-block h-2 w-3 rounded-sm bg-graphite-surface border border-line/40"
        />
        queued
      </span>
    </div>
  </div>
</template>
