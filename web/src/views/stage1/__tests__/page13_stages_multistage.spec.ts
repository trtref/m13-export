import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

const VIEW_PATH = resolve(__dirname, '../Page13Stages.vue')

function readView() {
  return readFileSync(VIEW_PATH, 'utf8')
}

describe('Page13Stages — Rule #16 multi-stage closure', () => {
  it('keeps the orphan scaffold but flips MULTI_STAGE_ORPHAN to false', () => {
    const src = readView()

    // J-R7.31.28 — the guard logic predicate evolved over the lifecycle
    // of the orphan closure. The original assertion locked the legacy
    // `!MULTI_STAGE_ORPHAN || stages.value.length === 0` predicate; the
    // current canAddStage uses `!MULTI_STAGE_ORPHAN && missionClass ===
    // 'multi-stage'` because the wiring is closed (Rule #16 G5 honest
    // copy fix) — adding stages is now gated on mission class, not on
    // backend wiring. The new contract: the orphan scaffold stays in
    // place (so the next contributor can re-arm it with a single edit)
    // AND the gate is structured as `!MULTI_STAGE_ORPHAN && <reason>`.
    expect(src).toContain('const MULTI_STAGE_ORPHAN = false')
    expect(src).toContain('canAddStage')
    expect(src).toMatch(
      /!MULTI_STAGE_ORPHAN\s*&&\s*vehicle\.draft\.missionClass\s*===\s*['"]multi-stage['"]/,
    )
  })

  it('allows the add-stage button in the closed multi-stage path', () => {
    const src = readView()

    // The template remains wired to the guard, but the guard is now
    // false-by-default, so operators can add stage 2+ after J-R7.7.5.21.
    expect(src).toContain(':disabled="!canAddStage"')
    expect(src).toContain('data-testid="add-stage-button"')
    expect(src).toContain('vehicle.update({ stages: [...stages.value, makeFreshStage(next)] })')
  })

  it('keeps the orphan branch alive for future re-arming', () => {
    const src = readView()

    // J-R7.31.31 — the entire Add-stage block is now wrapped in
    // `v-if="canAddStage || MULTI_STAGE_ORPHAN"`:
    //   * canAddStage=true (multi-stage)  → block visible, button enabled
    //   * MULTI_STAGE_ORPHAN=true          → block visible, button disabled
    //                                        with WIP banner (orphan re-arm)
    //   * single-stage / two-stage         → block ENTIRELY absent
    //
    // The contract: both gating conditions exist in the template so
    // the next contributor can flip MULTI_STAGE_ORPHAN back to true
    // without re-deriving the F12 fault class from scratch.
    expect(src).toMatch(/v-if=['"]canAddStage \|\| MULTI_STAGE_ORPHAN['"]/)
    expect(src).toMatch(/MOCK_DEBT\.yaml \+ UI_RUNTIME_REACH\.yaml/)
    expect(src).not.toContain('multi-stage-ui-orphan')
  })

  // J-R7.31.31 (2026-05-25) — Hide the entire Add-stage block on
  // single-stage / two-stage drafts. Pre-J-R7.31.31 the disabled
  // button + honest banner were shown on EVERY visit to Page 1.3 even
  // for single-stage rockets (the COMMON case — most catalog rockets
  // are single-stage). The banner was honest after J-R7.31.28 but
  // still NOISY: operators with no need to add stages still saw the
  // disabled state + the banner.
  //
  // The new contract: button + banner appear ONLY in multi-stage OR
  // in the orphan re-arm path. For single-stage / two-stage the
  // entire block is absent (no disabled button, no banner, no
  // visual noise). The cross-page contract: mission-class authoring
  // lives on Page 1.1 (with J-R7.31.22 toast-undo for destructive
  // drops); stages_count consequences live here.

  it('hides the entire Add-stage block on single-stage / two-stage drafts', () => {
    const src = readView()

    // The outer wrapper carries the v-if so the button + banner are
    // template-level absent (not just visually disabled) when neither
    // canAddStage nor MULTI_STAGE_ORPHAN is true. The contract is on
    // the v-if expression structure — not on the visual disabled state.
    expect(src).toMatch(
      /<div\s+v-if="canAddStage \|\| MULTI_STAGE_ORPHAN"\s+class="space-y-2"/,
    )
    // The honest mission-class banner template copy from J-R7.31.28
    // is REMOVED from the rendered template (it was honest but
    // redundant — the disabled state was UI noise that didn't help
    // anyone). The data-testid for the link is gone too.
    //
    // Three strip passes — pin the contract on the RENDERED template
    // only (not the docs or the computed body):
    //   1. Strip HTML `<!-- ... -->` comments so the J-R7.31.31
    //      closure-context comment doesn't trigger.
    //   2. Strip TS `// ...` line comments so the docstring inside
    //      `addStageDisabledReason` doesn't trigger.
    //   3. Strip the entire <script> block so the computed body
    //      (which still constructs the tooltip text for the orphan
    //      branch) doesn't trigger. The contract is template-only.
    const stripped = src
      .replace(/<!--[\s\S]*?-->/g, '')
      .replace(/^\s*\/\/.*$/gm, '')
      .replace(/<script\b[\s\S]*?<\/script>/g, '')
    expect(stripped).not.toContain('data-testid="add-stage-disabled-page11-link"')
    expect(stripped).not.toMatch(/Adding stages requires/)
    expect(stripped).not.toMatch(/stage\.vehicle\.mission-class/)
  })

  it('orphan branch banner is gated on (!canAddStage && MULTI_STAGE_ORPHAN)', () => {
    const src = readView()

    // The banner is now ORPHAN-ONLY: it appears only when (a) the
    // outer v-if passed via MULTI_STAGE_ORPHAN AND (b) canAddStage
    // is false. The two-branch v-if/v-else from J-R7.31.28 is
    // replaced by a single `v-if="!canAddStage && MULTI_STAGE_ORPHAN"`
    // so the banner code path stays minimal when the orphan flag
    // gets re-armed.
    expect(src).toMatch(
      /v-if=['"]\s*!canAddStage && MULTI_STAGE_ORPHAN\s*['"]/,
    )
    // The banner data-testid stays for orphan re-arm telemetry.
    expect(src).toContain('data-testid="add-stage-disabled-banner"')
    // J-I18N.PAGE-BODIES-2c — the legacy WIP wording migrated to the
    // catalogue (`stagesBody.addStageBannerWip`). The orphan branch now
    // renders the `t()` binding; the EN literal lives in messages.ts so
    // re-arming MULTI_STAGE_ORPHAN still surfaces the WIP copy.
    expect(src).toMatch(/t\('stagesBody\.addStageBannerWip'\)/)
    const messages = readFileSync(
      resolve(__dirname, '../../../i18n/messages.ts'),
      'utf8',
    )
    expect(messages).toMatch(/Backend wiring is WIP/)
  })

  it('addStageDisabledReason computed stays for tooltip rendering', () => {
    const src = readView()

    // The computed is no longer used for a v-if/v-else template
    // branch (J-R7.31.31 collapses the template to orphan-only),
    // but it stays for the button's :title attribute. The two-branch
    // logic still mirrors the orphan-vs-honest pair so a future flip
    // of MULTI_STAGE_ORPHAN re-arms the tooltip without churn.
    expect(src).toMatch(/if \(canAddStage\.value\) return undefined/)
    expect(src).toMatch(/if \(MULTI_STAGE_ORPHAN\)/)
    expect(src).toMatch(/multi-stage mission class/)
    // The button's :title binds to the computed so hover reveals the
    // disabled reason when the orphan branch fires.
    expect(src).toMatch(/:title="addStageDisabledReason"/)
  })
})
