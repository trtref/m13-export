/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-GS.3.2 — vitest mount suite for `<GainScheduleHeatmap>`.
//
// Eight contracts pinned (matches the J-GS.3.2 brief — the prompt
// asks for ≥ 6, we ship the 6 required + 2 extras for the
// `design_error` path because Rule #38 honest reporting + Rule #12
// adversarial robustness both ride on it):
//
//   1. Renders N×M <rect> cells for axes (5 × 4 axes → 20 cells).
//   2. Cell aria-labels carry mach + altitude + magnitude metadata.
//   3. Clicking a cell emits `cell-click` with the source cell.
//   4. Keyboard Enter on a cell triggers `cell-click` (a11y parity).
//   5. Modified cells render the amber-dot indicator (Rule #11/#38).
//   6. design_error cells render the red-X glyph (Rule #38).
//   7. Empty cells array still renders the SVG shell (no crash).
//   8. Non-Enter / non-Space keys emit `cell-keyup` for host nav.
//
// Rule #31 cat 9 — handler-execution proof: every emit assertion
// actually triggers the DOM event so a runtime crash inside the handler
// (e.g. `structuredClone(reactiveProxy)`) would surface as a test
// failure, not a silent "reach-only" pass.
//
// @req SR-DSN-GAIN-SCHEDULE-UI-001 Rule #29 (essential 9 / journey via DOM)
import { afterEach, describe, expect, it } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'

import GainScheduleHeatmap, {
  // eslint-disable-next-line @typescript-eslint/no-unused-vars
  type HeatmapCell,
} from '../GainScheduleHeatmap.vue'

// ─────────────────────────────────────────────────────────────────────
// Fixtures
// ─────────────────────────────────────────────────────────────────────
//
// `gridCells` builds a Mach × altitude product grid so each test gets
// the canonical 5×4 = 20-cell heatmap from the J-GS.3.x design spec.
// Magnitudes climb linearly with both axes so the colour ramp has a
// well-defined min / max range.

const MACH_AXIS_5 = [0.5, 1.0, 1.5, 2.0, 3.0]
const ALT_AXIS_4_M = [0, 5_000, 10_000, 20_000]

function gridCells(): HeatmapCell[] {
  const cells: HeatmapCell[] = []
  for (let i = 0; i < MACH_AXIS_5.length; i += 1) {
    for (let j = 0; j < ALT_AXIS_4_M.length; j += 1) {
      cells.push({
        i_mach: i,
        i_alt: j,
        mach: MACH_AXIS_5[i],
        altitude_m: ALT_AXIS_4_M[j],
        magnitude: 1 + i * 0.5 + j * 0.25,
      })
    }
  }
  return cells
}

let wrapper: VueWrapper | null = null

afterEach(() => {
  if (wrapper) {
    wrapper.unmount()
    wrapper = null
  }
})

function mountHeatmap(cells: HeatmapCell[]): VueWrapper {
  return mount(GainScheduleHeatmap, {
    props: {
      cells,
      machAxis: MACH_AXIS_5,
      altitudeAxisM: ALT_AXIS_4_M,
    },
  })
}

// ─────────────────────────────────────────────────────────────────────
// 1. Cell-count contract — 5 Mach × 4 altitude → 20 <rect> cells
// ─────────────────────────────────────────────────────────────────────

describe('GainScheduleHeatmap — render', () => {
  it('test #1: renders N×M cells matching the axis lengths', () => {
    const cells = gridCells()
    wrapper = mountHeatmap(cells)
    // Each cell paints exactly one <rect>; we read the canonical
    // testid prefix to avoid catching the rect-less SVG shell.
    const rects = wrapper.findAll('[data-testid^="heatmap-cell-"]')
    expect(rects.length).toBe(MACH_AXIS_5.length * ALT_AXIS_4_M.length)
    expect(rects.length).toBe(20)
  })

  it('test #7: empty cells array still mounts the SVG shell (no crash)', () => {
    // Defensive: a fresh wizard mount with no anchors yet must NOT
    // crash. Title + axes still paint because they read from the
    // axis props directly.
    wrapper = mount(GainScheduleHeatmap, {
      props: {
        cells: [],
        machAxis: MACH_AXIS_5,
        altitudeAxisM: ALT_AXIS_4_M,
      },
    })
    expect(wrapper.find('[data-testid="gain-schedule-heatmap"]').exists()).toBe(true)
    expect(wrapper.findAll('[data-testid^="heatmap-cell-"]').length).toBe(0)
    expect(wrapper.find('[data-testid="heatmap-title"]').text()).toContain('5 × 4')
  })
})

// ─────────────────────────────────────────────────────────────────────
// 2. Aria-label contract — every cell carries mach + altitude + magnitude
// ─────────────────────────────────────────────────────────────────────

describe('GainScheduleHeatmap — a11y aria-labels', () => {
  it('test #2: each cell aria-label carries Mach + altitude + magnitude', () => {
    wrapper = mountHeatmap(gridCells())
    const cell = wrapper.find('[data-testid="heatmap-cell-2-1"]') // Mach 1.5, alt 5 km
    expect(cell.exists()).toBe(true)
    const label = cell.attributes('aria-label') ?? ''
    expect(label).toContain('Mach 1.50')
    expect(label).toContain('5000 m')
    // Magnitude = 1 + 2*0.5 + 1*0.25 = 2.25 → toFixed(3) = "2.250"
    expect(label).toContain('2.250')
  })
})

// ─────────────────────────────────────────────────────────────────────
// 3-4. Activation contract — click + keyboard parity (Enter)
// ─────────────────────────────────────────────────────────────────────

describe('GainScheduleHeatmap — activation', () => {
  it('test #3: clicking a cell emits `cell-click` with the source cell', async () => {
    const cells = gridCells()
    wrapper = mountHeatmap(cells)
    const target = wrapper.find('[data-testid="heatmap-cell-3-2"]') // Mach 2.0, alt 10 km
    await target.trigger('click')

    const events = wrapper.emitted('cell-click')
    expect(events).toBeDefined()
    expect(events!.length).toBe(1)
    const payload = events![0][0] as HeatmapCell
    expect(payload.i_mach).toBe(3)
    expect(payload.i_alt).toBe(2)
    expect(payload.mach).toBe(2.0)
    expect(payload.altitude_m).toBe(10_000)
  })

  it('test #4: pressing Enter on a focused cell triggers `cell-click`', async () => {
    wrapper = mountHeatmap(gridCells())
    const target = wrapper.find('[data-testid="heatmap-cell-0-0"]')
    await target.trigger('keydown', { key: 'Enter' })

    const events = wrapper.emitted('cell-click')
    expect(events).toBeDefined()
    expect(events!.length).toBe(1)
    const payload = events![0][0] as HeatmapCell
    expect(payload.i_mach).toBe(0)
    expect(payload.i_alt).toBe(0)
  })

  it('test #8: non-activation keys emit `cell-keyup` for host roving focus', async () => {
    wrapper = mountHeatmap(gridCells())
    const target = wrapper.find('[data-testid="heatmap-cell-1-1"]')
    await target.trigger('keydown', { key: 'ArrowRight' })

    expect(wrapper.emitted('cell-click')).toBeUndefined()
    const events = wrapper.emitted('cell-keyup')
    expect(events).toBeDefined()
    expect(events!.length).toBe(1)
    const [cellPayload, keyPayload] = events![0] as [HeatmapCell, string]
    expect(cellPayload.i_mach).toBe(1)
    expect(cellPayload.i_alt).toBe(1)
    expect(keyPayload).toBe('ArrowRight')
  })
})

// ─────────────────────────────────────────────────────────────────────
// 5. Modified-cell indicator (Rule #11/#38)
// ─────────────────────────────────────────────────────────────────────

describe('GainScheduleHeatmap — modified indicator', () => {
  it('test #5: cells flagged as modified paint the amber-dot indicator', () => {
    const cells = gridCells()
    cells[3] = { ...cells[3], modified: true } // i_mach=0, i_alt=3 → flag it
    cells[7] = { ...cells[7], modified: true } // i_mach=1, i_alt=3 → and this
    wrapper = mountHeatmap(cells)

    // Two indicators should paint, at the matching (i_mach, i_alt) coords.
    const dots = wrapper.findAll('[data-testid^="heatmap-modified-"]')
    expect(dots.length).toBe(2)
    expect(wrapper.find('[data-testid="heatmap-modified-0-3"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="heatmap-modified-1-3"]').exists()).toBe(true)
    // Aria-label on the parent cell calls out "modified" so SR users
    // hear the state even though the dot itself is aria-hidden.
    const cell = wrapper.find('[data-testid="heatmap-cell-0-3"]')
    expect(cell.attributes('aria-label')).toContain('modified from baseline')
  })
})

// ─────────────────────────────────────────────────────────────────────
// 6. Design-error glyph (Rule #38 — never silently mis-paint failures)
// ─────────────────────────────────────────────────────────────────────

describe('GainScheduleHeatmap — design-error glyph', () => {
  it('test #6: cells with design_error paint the red-X glyph + grey fill', () => {
    const cells = gridCells()
    cells[12] = {
      ...cells[12],
      design_error: 'DARE non-convergence',
    }
    wrapper = mountHeatmap(cells)

    // One red-X glyph + the cell carries the failure reason in its
    // aria-label (Rule #38: never silently mask a failed anchor).
    const glyph = wrapper.find('[data-testid="heatmap-design-error-3-0"]')
    expect(glyph.exists()).toBe(true)
    expect(glyph.text()).toContain('×')

    const cell = wrapper.find('[data-testid="heatmap-cell-3-0"]')
    expect(cell.attributes('aria-label')).toContain('design failed: DARE non-convergence')
    // The failed cell paints grey (#444444), never the colour-ramp
    // colour the magnitude would imply. Sanity-check via attribute.
    expect(cell.attributes('fill')).toBe('#444444')
  })
})
