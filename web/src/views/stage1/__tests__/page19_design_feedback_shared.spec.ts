// SPDX-License-Identifier: Apache-2.0
//
// F3 closure (Rule #23 / #20 / #31) — single-instance design-feedback
// contract for the Stage 1 wizard.
//
// Pre-fix `Page19Review.vue` called `useDesignFeedback()` on its own,
// spawning a SECOND instance alongside the one `VehicleWizardLayout.vue`
// already owns (the layout drives `feedback.update(...)` on every draft /
// family / aero change and feeds the 3D CP/CG markers + the constraint
// badge overlay). Two instances each raced their own async WASM load and
// recomputed the identical Barrowman / ballistic numbers, so the review
// card could sit at "Awaiting frame + mass inputs" while the overlay on the
// same screen already had values — one screen, two answers.
//
// This spec (source-grep, matching the sibling card specs) locks the
// provide/inject contract so the dual instance cannot creep back:
//   1. `useDesignFeedback` exports the shared `designFeedbackKey`.
//   2. `VehicleWizardLayout` `provide`s its single instance under that key.
//   3. Page 1.9 `inject`s it and only falls back to a local instance when
//      the key is absent (isolated mount) — never an unconditional second
//      update loop under the live wizard.
//
// @req SR-UX-WIZARD-REVIEW-001 Rule #23 + Rule #20 + Rule #31
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = dirname(fileURLToPath(import.meta.url))
const PAGE19 = resolve(__dirname, '..', 'Page19Review.vue')
const LAYOUT = resolve(__dirname, '..', 'VehicleWizardLayout.vue')
const COMPOSABLE = resolve(
  __dirname,
  '..',
  '..',
  '..',
  'lib',
  'wasm',
  'useDesignFeedback.ts',
)

const read = (p: string): string => readFileSync(p, 'utf-8')

describe('F3 — shared useDesignFeedback instance (Rule #23 / #20 / #31)', () => {
  it('exports the shared injection key from the composable', () => {
    expect(read(COMPOSABLE)).toMatch(
      /export const designFeedbackKey\s*:\s*InjectionKey<DesignFeedback>/,
    )
  })

  it('the wizard layout provides its single instance under the key', () => {
    expect(read(LAYOUT)).toContain('provide(designFeedbackKey, feedback)')
  })

  it('Page 1.9 injects the shared instance instead of owning a second one', () => {
    const src = read(PAGE19)
    // Inject-first: under the live wizard this resolves to the layout's
    // instance, so no second WASM-load race / recomputation happens.
    expect(src).toContain('inject(designFeedbackKey')
    expect(src).toContain('injectedFeedback ?? useDesignFeedback()')
    // The local fallback driver is CONDITIONAL — only when the key is
    // absent (isolated mount). Under the wizard the layout is the sole
    // update driver, so the surfaces cannot desync.
    expect(src).toContain('if (!injectedFeedback)')
  })
})
