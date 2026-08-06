/**
 * GAPS §5.1 — Vitest regression guard for the Page13 canard panel.
 *
 * Mirrors the source-grep pattern used by `stabilization_mode.spec.ts`
 * + `actuator_sizing_card.spec.ts`. Locks the contract that:
 *
 *   1. The panel only renders when finLocation includes a forward
 *      control surface (canard / both) AND the stage has a canardGeom.
 *   2. All six geometry fields are present with stable testids.
 *   3. The fin-location buttons route through the new `setFinLocation`
 *      handler — not the legacy `patchStage` shortcut — so the canard
 *      panel auto-seeds on first selection.
 *   4. `freshCanardGeom` is the seed source (= the legacy heuristic),
 *      so existing draftToSpec fallback semantics survive untouched.
 *
 * @req SR-DSN-DECISION-001
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const PAGE13 = resolve(__dirname, '..', 'Page13Stages.vue')

function readPage(): string {
  return readFileSync(PAGE13, 'utf-8')
}

describe('GAPS §5.1 — Page13 canard geometry panel', () => {
  it('imports the CanardGeomSpec type', () => {
    const src = readPage()
    expect(src).toContain('CanardGeomSpec')
  })

  it('defines a freshCanardGeom seed function', () => {
    const src = readPage()
    expect(src).toContain('function freshCanardGeom(')
    // Confirms the seed mirrors the legacy heuristic — Math.min(refL*0.1, refD*2.0).
    expect(src).toContain('Math.min(refL * 0.1, refD * 2.0)')
  })

  it('exposes a setFinLocation handler that auto-seeds canardGeom', () => {
    const src = readPage()
    expect(src).toContain('function setFinLocation(')
    // Auto-seed gate — must check both forward locations and !canardGeom.
    expect(src).toMatch(/wantsCanard\s*=\s*loc\s*===\s*'canard'\s*\|\|\s*loc\s*===\s*'both'/)
    expect(src).toContain('!stage.canardGeom')
    expect(src).toContain('canardGeom: freshCanardGeom(frameD, frameL)')
  })

  it('routes the fin-location picker through setFinLocation', () => {
    const src = readPage()
    expect(src).toContain('@click="setFinLocation(idx, loc.value)"')
    // The legacy shortcut must NOT survive — would skip the auto-seed.
    expect(src).not.toContain('@click="patchStage(idx, { finLocation: loc.value })"')
  })

  it('ships a per-field patcher for the canard panel inputs', () => {
    const src = readPage()
    expect(src).toContain('function patchCanardField(')
    expect(src).toContain("'root_chord_m'")
    expect(src).toContain("'tip_chord_m'")
    expect(src).toContain("'span_m'")
    expect(src).toContain("'sweep_deg'")
    expect(src).toContain("'thickness_m'")
    expect(src).toContain("'position_from_tail_m'")
  })

  it('renders the panel only when finLocation includes canard AND canardGeom is present', () => {
    const src = readPage()
    // Triple guard: 'canard', 'both', AND non-null canardGeom — without
    // any of these, the operator could see zero-valued fields.
    expect(src).toMatch(
      // Whitespace-tolerant (\s*) so a prettier multiline-attribute reformat
      // (v-if="\n  (…) &&\n  s.canardGeom\n") still matches the same condition.
      /v-if="\s*\(s\.finLocation === 'canard'\s*\|\|\s*s\.finLocation === 'both'\)\s*&&\s*s\.canardGeom\s*"/,
    )
    expect(src).toContain('data-testid="`stage-${idx}-canard-panel`"')
  })

  it('exposes the six geometry fields via stable testids', () => {
    const src = readPage()
    for (const fld of [
      'canard-root_chord',
      'canard-tip_chord',
      'canard-span',
      'canard-sweep',
      'canard-thickness',
      'canard-position',
    ]) {
      expect(src).toContain(`stage-\${idx}-${fld}`)
    }
  })

  it('cites GAPS §5.1 + draftToSpec attribution in the hint footer', () => {
    const src = readPage()
    expect(src).toContain('GAPS §5.1')
    expect(src).toContain('draftToSpec.ts')
  })
})
