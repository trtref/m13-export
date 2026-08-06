// SPDX-License-Identifier: Apache-2.0
//
// F2 closure (Rule #34 — Approximation Fidelity Contract). Every design-time
// decision surface on the Page 1.9 Review screen must (1) carry an
// `EstimateBadge` so the operator reads the verdict as a design-time estimate
// (not a flight clearance), and (2) have a fidelity-contract entry in
// docs/system/APPROXIMATION_REGISTRY.yaml.
//
// Pre-fix only the Max-Q card carried a badge; the static-stability traffic
// light, the control-authority DANGER banner, the actuator-sizing
// Pass/Warn/Fail verdict, and the cross-stage coupling violation list were
// all driven by design-time estimates (Barrowman on heuristic geometry,
// first-order trim at max-Q, etc.) with no estimate label and no registry
// entry. This source-grep spec is the greppable stand-in for the scheduled
// CI gates `tools/check_estimate_labeling.py` +
// `tools/check_approximation_contract.py`.
//
// @req SR-UX-WIZARD-REVIEW-001 Rule #34
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = dirname(fileURLToPath(import.meta.url))
const PAGE19 = resolve(__dirname, '..', 'Page19Review.vue')
// __tests__ → stage1 → views → src → web → repo-root, then docs/system/.
const REGISTRY = resolve(
  __dirname,
  '..',
  '..',
  '..',
  '..',
  '..',
  'docs',
  'system',
  'APPROXIMATION_REGISTRY.yaml',
)

// J-I18N.PAGE-BODIES-2c — Page 1.9 prose migrated to the i18n catalogue
// (`reviewBody` namespace). Source-text honesty contracts now assert the
// EN literal in messages.ts + the `t()` binding in the .vue.
const MESSAGES = resolve(__dirname, '..', '..', '..', 'i18n', 'messages.ts')

const read = (p: string): string => readFileSync(p, 'utf-8')

describe('F2 — Rule #34 estimate labeling on Page 1.9', () => {
  it('imports the EstimateBadge primitive', () => {
    expect(read(PAGE19)).toMatch(
      /import EstimateBadge from ["']@\/components\/composer\/EstimateBadge\.vue["']/,
    )
  })

  it('renders an EstimateBadge on every design-time decision surface', () => {
    const count = (read(PAGE19).match(/<EstimateBadge/g) ?? []).length
    // max-Q + static stability + control authority + coupling. (The
    // actuator-sizing surface was removed from the vehicle review in
    // J-ACTUATOR-STAGE-MOVE, 2026-05-30 — fin servos are sized at the
    // hardware stage, not Stage 1; the demand stays in Control Authority.)
    expect(count).toBeGreaterThanOrEqual(4)
  })

  it('static-stability card names the authoritative sources (finding #4 — Rule #18 + #34)', () => {
    // The heuristic-geometry Barrowman estimate must point the operator at
    // the authoritative figures (catalog-derived `stability` block + 6-DoF
    // run) so the displayed number is not mistaken for the truth. The
    // catalog `stability` block + RocketSpec wiring land in J-R7.10.2; until
    // then this labelling closes the honesty gap.
    expect(read(PAGE19)).toMatch(/t\(["']reviewBody\.smFooter["']\)/)
    const messages = read(MESSAGES)
    expect(messages).toContain('authoritative margin is the derived')
    expect(messages).toContain('6-DoF run')
  })

  it('registers each Page 1.9 estimator in APPROXIMATION_REGISTRY.yaml', () => {
    const reg = read(REGISTRY)
    // `actuator_sizing_match` is intentionally NOT in this list — its card
    // was removed from the vehicle review (J-ACTUATOR-STAGE-MOVE); the
    // composer + its registry entry stay (orphaned pending Stage 6 wiring,
    // see MOCK_DEBT::actuator-sizing-composer-ui-orphan).
    for (const id of [
      'static_margin_barrowman',
      'control_authority_firstorder',
      'cross_stage_coupling_rules',
      'ballistic_estimator_3dof',
    ]) {
      expect(reg).toContain(`id: ${id}`)
    }
  })
})
