/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-GS.3.3 — vitest mount suite for `<GainCellEditor>`.
//
// Eight contracts pinned (matches the J-GS.3.3 brief — the prompt
// asks for ≥ 6, we ship the 6 required + 2 extras for the
// `design_error` banner + ESC-to-close because both are first-class
// failure-loud surfaces per Rule #13):
//
//   1. LQR mode renders the 3 × 6 K matrix input grid.
//   2. three-loop mode renders the four scalar inputs (k_a..k_roll).
//   3. `readonly` disables every input + the Save button.
//   4. Save emits `save` with (i_mach, i_alt) + edited values.
//   5. Cancel + close (×) buttons both emit `close`.
//   6. Invalid (NaN / Infinity) input disables Save (Rule #12 guard).
//   7. `design_error` payload paints the alert banner verbatim.
//   8. ESC key dismisses an open editor (parity with the other modals).
//
// Same handler-execution discipline as the heatmap suite — every
// emit-checking test actually drives the DOM event so a runtime crash
// inside a handler (e.g. `structuredClone(reactiveProxy)`) would fail
// the test, not pass it silently (Rule #31 cat 9, AGENTS §6.1b).
//
// @req SR-DSN-GAIN-SCHEDULE-UI-002 Rule #12 Rule #13 Rule #18 Rule #29
import { afterEach, describe, expect, it } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'

import GainCellEditor, {
  type GainCellPayload,
  type GainCellSavePayload,
  type GainControllerKind,
} from '../GainCellEditor.vue'

// ─────────────────────────────────────────────────────────────────────
// Fixture builders
// ─────────────────────────────────────────────────────────────────────

function makeLqrCell(overrides: Partial<GainCellPayload> = {}): GainCellPayload {
  // 3×6 K matrix: row = (pitch | yaw | roll) commands, col = (q, r, p,
  // theta, psi, phi) states. Numbers are illustrative — they only
  // need to round-trip through the editor unchanged.
  return {
    i_mach: 1,
    i_alt: 2,
    mach: 1.0,
    altitude_m: 10_000,
    K: [
      [0.10, 0.20, 0.30, 0.40, 0.50, 0.60],
      [0.11, 0.21, 0.31, 0.41, 0.51, 0.61],
      [0.12, 0.22, 0.32, 0.42, 0.52, 0.62],
    ],
    ...overrides,
  }
}

function makeThreeLoopCell(overrides: Partial<GainCellPayload> = {}): GainCellPayload {
  return {
    i_mach: 0,
    i_alt: 1,
    mach: 0.5,
    altitude_m: 5_000,
    k_a: 1.5,
    k_q: 0.8,
    k_d: 0.3,
    k_roll: 0.6,
    ...overrides,
  }
}

let wrapper: VueWrapper | null = null

afterEach(() => {
  if (wrapper) {
    wrapper.unmount()
    wrapper = null
  }
})

interface MountOpts {
  isOpen?: boolean
  cell?: GainCellPayload | null
  controllerKind?: GainControllerKind
  readonly?: boolean
}

function mountEditor(opts: MountOpts = {}): VueWrapper {
  // `'cell' in opts` (not `opts.cell ??`) so an explicit `cell: null`
  // round-trips to the prop verbatim. The `??` operator would fall
  // back on null and silently substitute the default LQR cell — the
  // exact F30-class bug pattern this test suite needs to guard.
  const cellProp: GainCellPayload | null = 'cell' in opts
    ? (opts.cell ?? null)
    : makeLqrCell()
  return mount(GainCellEditor, {
    props: {
      isOpen: opts.isOpen ?? true,
      cell: cellProp,
      controllerKind: opts.controllerKind ?? 'lqr',
      readonly: opts.readonly ?? false,
    },
    // jsdom does not render <Transition> internals; let the modal
    // body render directly so we can probe the inputs.
    attachTo: document.body,
  })
}

// ─────────────────────────────────────────────────────────────────────
// 1. LQR matrix mode
// ─────────────────────────────────────────────────────────────────────

describe('GainCellEditor — LQR matrix mode', () => {
  it('test #1: LQR mode renders the 3 × 6 K matrix input grid', () => {
    wrapper = mountEditor({ controllerKind: 'lqr', cell: makeLqrCell() })
    // 3 rows × 6 cols = 18 number inputs in the K editor.
    const cells = wrapper.findAll('[data-testid^="gain-cell-editor-k-"]')
    expect(cells.length).toBe(18)
    // Spot-check a couple of cells carry their initial values.
    expect(
      (wrapper.find('[data-testid="gain-cell-editor-k-0-0"]').element as HTMLInputElement).value,
    ).toBe('0.1')
    expect(
      (wrapper.find('[data-testid="gain-cell-editor-k-2-5"]').element as HTMLInputElement).value,
    ).toBe('0.62')
  })
})

// ─────────────────────────────────────────────────────────────────────
// 2. three-loop scalar mode
// ─────────────────────────────────────────────────────────────────────

describe('GainCellEditor — three-loop scalar mode', () => {
  it('test #2: three-loop mode renders the four scalar inputs', () => {
    wrapper = mountEditor({
      controllerKind: 'three-loop',
      cell: makeThreeLoopCell(),
    })
    // LQR matrix panel should NOT render in this mode.
    expect(wrapper.find('[data-testid="gain-cell-editor-lqr-panel"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="gain-cell-editor-three-loop-panel"]').exists()).toBe(true)
    // The four scalar inputs are present and pre-filled from the cell.
    expect(
      (wrapper.find('[data-testid="gain-cell-editor-k-a"]').element as HTMLInputElement).value,
    ).toBe('1.5')
    expect(
      (wrapper.find('[data-testid="gain-cell-editor-k-q"]').element as HTMLInputElement).value,
    ).toBe('0.8')
    expect(
      (wrapper.find('[data-testid="gain-cell-editor-k-d"]').element as HTMLInputElement).value,
    ).toBe('0.3')
    expect(
      (wrapper.find('[data-testid="gain-cell-editor-k-roll"]').element as HTMLInputElement).value,
    ).toBe('0.6')
  })
})

describe('GainCellEditor — unsupported controller placeholders', () => {
  it('keeps dynamic-inversion cells view-only until a dedicated editor exists', async () => {
    wrapper = mountEditor({
      controllerKind: 'dynamic-inversion',
      cell: makeThreeLoopCell(),
    })
    expect(wrapper.find('[data-testid="gain-cell-editor-unsupported-note"]').exists()).toBe(true)

    const save = wrapper.find('[data-testid="gain-cell-editor-save"]')
    expect((save.element as HTMLButtonElement).disabled).toBe(true)
    await save.trigger('click')
    expect(wrapper.emitted('save')).toBeUndefined()
  })
})

// ─────────────────────────────────────────────────────────────────────
// 3. readonly (strict-mode) lock
// ─────────────────────────────────────────────────────────────────────

describe('GainCellEditor — readonly (strict mode)', () => {
  it('test #3: readonly disables every K input + the Save button', () => {
    wrapper = mountEditor({
      controllerKind: 'lqr',
      cell: makeLqrCell(),
      readonly: true,
    })
    // Lock banner renders for SR users.
    expect(wrapper.find('[data-testid="gain-cell-editor-readonly-banner"]').exists()).toBe(true)
    // Every K input carries `disabled`.
    const inputs = wrapper.findAll('[data-testid^="gain-cell-editor-k-"]')
    expect(inputs.length).toBe(18)
    for (const input of inputs) {
      expect((input.element as HTMLInputElement).disabled).toBe(true)
    }
    // Save + Reset both disabled.
    const save = wrapper.find('[data-testid="gain-cell-editor-save"]')
    expect((save.element as HTMLButtonElement).disabled).toBe(true)
    const reset = wrapper.find('[data-testid="gain-cell-editor-reset"]')
    expect((reset.element as HTMLButtonElement).disabled).toBe(true)
  })
})

// ─────────────────────────────────────────────────────────────────────
// 4. Save round-trip (edit a value → Save → check emit payload)
// ─────────────────────────────────────────────────────────────────────

describe('GainCellEditor — Save round-trip', () => {
  it('test #4: Save emits with i_mach/i_alt + edited K values', async () => {
    wrapper = mountEditor({ controllerKind: 'lqr', cell: makeLqrCell() })
    // Edit K[0][0] from 0.10 → 0.99.
    const k00 = wrapper.find('[data-testid="gain-cell-editor-k-0-0"]')
    await k00.setValue('0.99')
    // Click Save.
    await wrapper.find('[data-testid="gain-cell-editor-save"]').trigger('click')

    const saveEvents = wrapper.emitted('save')
    expect(saveEvents).toBeDefined()
    expect(saveEvents!.length).toBe(1)
    const payload = saveEvents![0][0] as GainCellSavePayload
    expect(payload.i_mach).toBe(1)
    expect(payload.i_alt).toBe(2)
    expect(payload.K).toBeDefined()
    expect(payload.K![0][0]).toBe(0.99)
    // Other cells should be unchanged.
    expect(payload.K![0][5]).toBe(0.60)
    expect(payload.K![2][5]).toBe(0.62)
    // Save also emits close so the host can dismiss the modal.
    expect(wrapper.emitted('close')).toBeDefined()
  })

  it('three-loop Save round-trips the four scalar gains', async () => {
    wrapper = mountEditor({
      controllerKind: 'three-loop',
      cell: makeThreeLoopCell(),
    })
    await wrapper.find('[data-testid="gain-cell-editor-k-a"]').setValue('2.5')
    await wrapper.find('[data-testid="gain-cell-editor-save"]').trigger('click')

    const events = wrapper.emitted('save')
    expect(events).toBeDefined()
    const payload = events![0][0] as GainCellSavePayload
    expect(payload.i_mach).toBe(0)
    expect(payload.i_alt).toBe(1)
    expect(payload.k_a).toBe(2.5)
    expect(payload.k_q).toBe(0.8) // unchanged
  })
})

// ─────────────────────────────────────────────────────────────────────
// 5. Cancel + close (×) paths both emit `close`
// ─────────────────────────────────────────────────────────────────────

describe('GainCellEditor — dismiss paths', () => {
  it('test #5a: Cancel button emits `close`', async () => {
    wrapper = mountEditor()
    await wrapper.find('[data-testid="gain-cell-editor-cancel"]').trigger('click')
    expect(wrapper.emitted('close')).toBeDefined()
    expect(wrapper.emitted('close')!.length).toBe(1)
    expect(wrapper.emitted('save')).toBeUndefined()
  })

  it('test #5b: × (close icon) button also emits `close`', async () => {
    wrapper = mountEditor()
    await wrapper.find('[data-testid="gain-cell-editor-close"]').trigger('click')
    expect(wrapper.emitted('close')).toBeDefined()
    expect(wrapper.emitted('save')).toBeUndefined()
  })

  it('Reset button emits `reset` (parent owns the re-derive action)', async () => {
    wrapper = mountEditor()
    await wrapper.find('[data-testid="gain-cell-editor-reset"]').trigger('click')
    expect(wrapper.emitted('reset')).toBeDefined()
    expect(wrapper.emitted('reset')!.length).toBe(1)
  })
})

// ─────────────────────────────────────────────────────────────────────
// 6. NaN / Infinity input disables Save (Rule #12 adversarial guard)
// ─────────────────────────────────────────────────────────────────────

describe('GainCellEditor — Rule #12 NaN guard', () => {
  // The Rule #12 failure mode we have to defend against is NOT "the
  // operator types `abc` in a number input" — `<input type="number">`
  // already sanitises that to "" + a constraint-validation flag. The
  // real failure modes are:
  //   (a) upstream design tool emits NaN at a failed anchor and the
  //       editor opens on that anchor for a sandbox what-if;
  //   (b) JSON round-trip serialises NaN as `null` or `"NaN"`, and a
  //       later coercion produces NaN in the editing buffer;
  //   (c) imported telemetry feeds an Infinity into one cell.
  // We drive NaN / Infinity through the data path because that is the
  // actual surface the editor has to guard.

  it('test #6: a K cell containing NaN disables the Save button', async () => {
    const badCell = makeLqrCell()
    badCell.K![1][1] = Number.NaN
    wrapper = mountEditor({ controllerKind: 'lqr', cell: badCell })
    const save = wrapper.find('[data-testid="gain-cell-editor-save"]')
    expect((save.element as HTMLButtonElement).disabled).toBe(true)
    // No save emit even if the operator brute-force-clicks the button.
    await save.trigger('click')
    expect(wrapper.emitted('save')).toBeUndefined()
  })

  it('a K cell containing Infinity also disables the Save button', () => {
    const badCell = makeLqrCell()
    badCell.K![0][3] = Number.POSITIVE_INFINITY
    wrapper = mountEditor({ controllerKind: 'lqr', cell: badCell })
    const save = wrapper.find('[data-testid="gain-cell-editor-save"]')
    expect((save.element as HTMLButtonElement).disabled).toBe(true)
  })

  it('three-loop cell with NaN k_q disables the Save button', () => {
    const badCell = makeThreeLoopCell()
    badCell.k_q = Number.NaN
    wrapper = mountEditor({ controllerKind: 'three-loop', cell: badCell })
    const save = wrapper.find('[data-testid="gain-cell-editor-save"]')
    expect((save.element as HTMLButtonElement).disabled).toBe(true)
  })
})

// ─────────────────────────────────────────────────────────────────────
// 7. design_error banner (Rule #38 — fail-loud surface)
// ─────────────────────────────────────────────────────────────────────

describe('GainCellEditor — design_error banner', () => {
  it('test #7: cells with design_error paint the alert banner verbatim', () => {
    wrapper = mountEditor({
      cell: makeLqrCell({ design_error: 'DARE non-convergence' }),
    })
    const banner = wrapper.find('[data-testid="gain-cell-editor-design-error"]')
    expect(banner.exists()).toBe(true)
    expect(banner.text()).toContain('DARE non-convergence')
    // Banner is `role="alert"` so SR users hear it announce on mount.
    expect(banner.attributes('role')).toBe('alert')
  })

  it('absent design_error does NOT render the alert banner', () => {
    wrapper = mountEditor({ cell: makeLqrCell({ design_error: null }) })
    expect(wrapper.find('[data-testid="gain-cell-editor-design-error"]').exists()).toBe(false)
  })
})

// ─────────────────────────────────────────────────────────────────────
// 8. ESC-to-close + lifecycle guards
// ─────────────────────────────────────────────────────────────────────

describe('GainCellEditor — lifecycle', () => {
  it('test #8: ESC key dismisses an open editor', async () => {
    wrapper = mountEditor()
    // Fire a document-level Escape; the handler is bound on mount.
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await wrapper.vm.$nextTick()
    expect(wrapper.emitted('close')).toBeDefined()
  })

  it('isOpen=false → editor is not in the DOM at all', () => {
    wrapper = mountEditor({ isOpen: false })
    expect(wrapper.find('[data-testid="gain-cell-editor"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="gain-cell-editor-modal"]').exists()).toBe(false)
  })

  it('cell=null → editor renders nothing even when isOpen=true', () => {
    wrapper = mountEditor({ isOpen: true, cell: null })
    expect(wrapper.find('[data-testid="gain-cell-editor"]').exists()).toBe(false)
  })

  it('h-infinity mode shows the deferred-placeholder note', () => {
    wrapper = mountEditor({
      controllerKind: 'h-infinity',
      cell: {
        i_mach: 0,
        i_alt: 0,
        mach: 0.5,
        altitude_m: 0,
      },
    })
    expect(wrapper.find('[data-testid="gain-cell-editor-hinf-note"]').exists()).toBe(true)
    // Save stays disabled in h-infinity mode (placeholder only).
    const save = wrapper.find('[data-testid="gain-cell-editor-save"]')
    expect((save.element as HTMLButtonElement).disabled).toBe(true)
  })
})
