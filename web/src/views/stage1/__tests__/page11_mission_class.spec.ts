/**
 * J-R7.7.5.13 — Source-shape tests for `Page11MissionClass.vue`.
 *
 * Locks five consumer-side contracts so the wizard's Mission Class
 * page stays wired to the canonical taxonomy + the vehicle store:
 *
 *   1. The page imports the canonical mission-class type +
 *      registries (`MISSION_CLASSES`, `CLASS_META`, `MissionClass`)
 *      from `@/types/vehicle`. No parallel/local fork.
 *   2. The picker emits the three canonical values
 *      (`single-stage` / `two-stage` / `multi-stage`) and writes them
 *      into `useVehicleStore` via the `update({ missionClass })`
 *      backend-PATCH path.
 *   3. ARIA radiogroup semantics for accessibility +
 *      data-testid attributes that downstream Playwright suites
 *      grab onto (`mission-class-section` +
 *      `mission-class-{single,two,multi}-stage`).
 *   4. The continue gate (`canContinue`) is bound to the store's
 *      `missionClass !== null` predicate — not a local flag.
 *   5. The `pick()` handler routes every click through
 *      `vehicle.update({ missionClass })`, the same code path the
 *      Rule #14 wire-level test in `test_vehicles.py` exercises.
 *
 * Same source-text pattern as `page22_launch_mode.spec.ts` because
 * `@vue/test-utils` is not installed in this repo.
 *
 * @req SR-DSN-TAXONOMY-001 SR-DSN-TAXONOMY-002 SR-DSN-CATALOG-PROP-002
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const VIEW = resolve(__dirname, '..', 'Page11MissionClass.vue')
// J-I18N.PAGE-BODIES — the Undo label moved to the i18n catalogue.
const MESSAGES = resolve(__dirname, '..', '..', '..', 'i18n', 'messages.ts')

function readView(): string {
  return readFileSync(VIEW, 'utf-8')
}

function readMessages(): string {
  return readFileSync(MESSAGES, 'utf-8')
}

describe('Page11MissionClass — type imports', () => {
  it('imports the canonical taxonomy registries (no local fork)', () => {
    const src = readView()
    expect(src).toMatch(/from '@\/types\/vehicle'/)
    expect(src).toContain('MISSION_CLASSES')
    expect(src).toContain('CLASS_META')
    expect(src).toContain('MissionClass')
  })

  it('reads missionClass through the vehicle store', () => {
    const src = readView()
    // Read path — `vehicle.draft.missionClass` drives the active-pill
    // styling and the `canContinue` gate.
    expect(src).toContain('vehicle.draft.missionClass')
  })

  it('writes missionClass via setMissionClass (J-R7.7.5.14 invariant guard)', () => {
    const src = readView()
    // J-R7.7.5.14 — Until this session, `pick()` wrote
    // `vehicle.update({missionClass: value})` directly, leaving
    // `draft.stages.length` decoupled. The user surfaced the bug on
    // Qabthah1: picking "Two-stage" left `stages` at 1 entry and the
    // rest of the wizard kept rendering single-stage.
    //
    // The fix routes every click through the store's
    // `setMissionClass(value)` action, which atomically reconciles
    // both fields. This contract test prevents a future refactor
    // from silently re-introducing the gap.
    expect(src).toMatch(/vehicle\.setMissionClass\(\s*value\s*\)/)
    // The legacy `vehicle.update({missionClass: ...})` shape MUST be
    // gone — direct writes leave the staging invariant unchecked.
    expect(src).not.toMatch(
      /vehicle\.update\(\s*\{\s*missionClass\s*:/,
    )
  })
})

describe('Page11MissionClass — three canonical choices', () => {
  it('drives the picker from the MISSION_CLASSES tuple (codegen-locked)', () => {
    const src = readView()
    // The .map(...) walks the canonical tuple — no hard-coded array
    // of three labels — so adding a fourth mission class in
    // shared/schemas/vehicle_taxonomy.yaml flows through codegen
    // straight to the UI.
    expect(src).toMatch(/MISSION_CLASSES\.map\(/)
  })

  it('renders the three canonical staging values as testids', () => {
    const src = readView()
    // `:data-testid="`mission-class-${c.value}`"` resolves to one of
    // these three at runtime; Playwright + Vitest both grab the
    // literal strings via the template attribute.
    expect(src).toContain(':data-testid="`mission-class-${c.value}`"')
    // The .value field on each entry comes straight from
    // MISSION_CLASSES — assert the three canonical staging ids are
    // documented in the icon table so a typo would surface here.
    expect(src).toContain("'single-stage'")
    expect(src).toContain("'two-stage'")
    expect(src).toContain("'multi-stage'")
  })
})

describe('Page11MissionClass — accessibility + testids', () => {
  it('exposes ARIA radiogroup + radio semantics', () => {
    const src = readView()
    expect(src).toContain('role="radiogroup"')
    expect(src).toContain('role="radio"')
    expect(src).toContain(
      ':aria-checked="vehicle.draft.missionClass === c.value"',
    )
  })

  it('surfaces the section-level + per-option testids', () => {
    const src = readView()
    expect(src).toContain('data-testid="mission-class-section"')
    expect(src).toContain(':data-testid="`mission-class-${c.value}`"')
  })
})

describe('Page11MissionClass — continue gate', () => {
  it('binds canContinue to the store predicate (no local flag)', () => {
    const src = readView()
    // SR-DSN-TAXONOMY-002 — staging is the *only* gating signal here;
    // the dynamics regime lives on `family` (Page 1.0). The local
    // computed therefore reads straight from the store.
    expect(src).toMatch(
      /canContinue\s*=\s*computed\(\s*\(\)\s*=>\s*vehicle\.draft\.missionClass\s*!==\s*null\s*\)/,
    )
  })

  it('passes the continue gate to WizardFooter (drives nav unlocking)', () => {
    const src = readView()
    expect(src).toContain('<WizardFooter :pages="WIZARD_PAGES" :can-continue="canContinue"')
  })
})

describe('Page11MissionClass — pick handler', () => {
  it('routes non-orphan clicks through `vehicle.setMissionClass(value)`', () => {
    const src = readView()
    // J-R7.7.5.14 — `pick()` MUST land in the store action that
    // reconciles `draft.stages.length` with the canonical
    // `CLASS_META[value].numStages`. The previous direct-write path
    // (`vehicle.update({missionClass: value})`) silently produced a
    // mismatched draft — picking "Two-stage" left stages at 1.
    expect(src).toContain('vehicle.setMissionClass(value)')
    // No silent local state — `pick()` MUST land in the store so the
    // debounced PATCH (`flush()` in `useVehicleStore`) propagates the
    // operator's choice to the backend record. Rule #3 (backend SoT).
    expect(src).not.toMatch(/local(missionClass|Class)\s*=/)
  })

  // J-R7.7.5.21 — Rule #16 (Runtime Reachability Invariant) closure
  // ─────────────────────────────────────────────────────────────────
  // The inaugural orphan set ('two-stage' + 'multi-stage') was closed
  // when J-R7.7.5.15..21 wired the live multi-stage runtime end-to-end.
  // The scaffolding (set + isOrphan + click guard + WIP banner) stays
  // in place so the next contributor adding a UI feature ahead of its
  // backend can re-arm Rule #16 with a single edit. These tests
  // assert the scaffolding is intact AND that no mission class is
  // currently treated as orphan (multi-stage is reachable).

  it('keeps the Rule #16 scaffold (empty orphan set + isOrphan helper)', () => {
    const src = readView()
    // The set + helper + readonly type all stay so re-arming is a
    // one-line edit. The empty literal is the only thing that flips
    // when Rule #16 closes for an existing orphan.
    expect(src).toContain('ORPHAN_MISSION_CLASSES')
    expect(src).toContain('ReadonlySet<MissionClass>')
    expect(src).toMatch(/new Set<MissionClass>\(\s*\)/)
    expect(src).toMatch(/function isOrphan\s*\(/)
  })

  it('does NOT mark multi-stage / two-stage as orphan (closed in J-R7.7.5.21)', () => {
    const src = readView()
    // Belt-and-braces: any future commit that re-adds the literals
    // to the orphan set must explicitly reopen Rule #16 here.
    // The `Set<MissionClass>(...)` literal must remain empty.
    const setLiteral = src.match(/new Set<MissionClass>\(([^)]*)\)/)?.[1] ?? ''
    expect(setLiteral.trim()).toBe('')
    // Backstop: the literal strings must not appear inside any
    // `ORPHAN_MISSION_CLASSES.add(...)` or array initializer either.
    expect(src).not.toMatch(/ORPHAN_MISSION_CLASSES[^\n]*'two-stage'/)
    expect(src).not.toMatch(/ORPHAN_MISSION_CLASSES[^\n]*'multi-stage'/)
  })

  it('keeps the click-time orphan guard for future re-arming', () => {
    const src = readView()
    // Click handler still guards with `isOrphan(value)` even though
    // today no class is orphan — the guard MUST stay in place so
    // re-adding entries to the set instantly takes effect.
    expect(src).toMatch(/if \(isOrphan\(value\)\)/)
    expect(src).toContain('console.warn')
    // The guard message refers to Rule #16 + MOCK_DEBT.yaml /
    // UI_RUNTIME_REACH.yaml without naming any one specific orphan,
    // so the message survives the closure.
    expect(src).toMatch(/MOCK_DEBT\.yaml/)
    expect(src).toMatch(/UI_RUNTIME_REACH\.yaml/)
  })

  it('keeps the WIP banner + aria-disabled scaffold for future orphans', () => {
    const src = readView()
    // The visual disclosure stays in the template so re-arming is
    // free — adding an entry to the set immediately surfaces the
    // banner + tooltip + disabled state with no template changes.
    expect(src).toContain('mission-class-${c.value}-orphan-banner')
    // J-R7.31.5 (signed-draft guard) widened the aria/disabled
    // bindings from `c.orphan` alone to `c.orphan || isSigned` so
    // signed drafts also block clicks (defence in depth — the
    // store's signed-draft guard already rejects writes, but
    // disabling the button at the DOM level prevents the click
    // event from firing at all). The orphan scaffold survives
    // intact: `c.orphan` is still the first disjunct, so re-arming
    // the orphan set still gates clicks correctly. Pinned via
    // regex (not literal `toContain`) so future signed-related
    // additions don't trip this assertion.
    expect(src).toMatch(/:aria-disabled="c\.orphan(\s*\|\|\s*\w+)*"/)
    expect(src).toMatch(/:disabled="c\.orphan(\s*\|\|\s*\w+)*"/)
    // Generic Rule #16 messaging — no longer references the closed
    // multi-stage-ui-orphan id.
    expect(src).toMatch(/MOCK_DEBT\.yaml \+ UI_RUNTIME_REACH\.yaml/)
    expect(src).not.toContain('multi-stage-ui-orphan')
  })

  it('keeps signed catalog references readable while still disabled', () => {
    const src = readView()

    expect(src).toContain('data-testid="mission-class-readonly-notice"')
    expect(src).toContain('readOnlyCopyPrefix')
    expect(src).toContain('signedReadOnly')
    expect(src).toMatch(/missionClassBody\.\$\{readOnlyCopyPrefix\}Title/)
    expect(src).toMatch(/missionClassBody\.\$\{readOnlyCopyPrefix\}Body/)
    expect(src).toContain('outline-warning/35')
    expect(src).toMatch(/:disabled="c\.orphan \|\| isSigned"/)

    const buttonClassBinding =
      src.match(/c\.orphan[\s\S]*?isSigned && !c\.orphan \? 'cursor-not-allowed'/)?.[0] ?? ''
    expect(buttonClassBinding).toContain(
      "c.orphan\n              ? 'cursor-not-allowed border-line bg-graphite-surface/20 opacity-60'",
    )
    expect(buttonClassBinding).toContain(
      "isSigned && !c.orphan ? 'cursor-not-allowed'",
    )
    expect(buttonClassBinding).not.toMatch(/c\.orphan\s*\|\|\s*isSigned[\s\S]*opacity-60/)
  })
})

// The vehicle workspace deliberately has no baseline-diff/revert UI.
// Editing remains direct after a catalog item is forked.
describe('Page11MissionClass — retired comparison UI', () => {
  it('renders editable radios without modified badges or diff helpers', () => {
    const src = readView()
    expect(src).not.toContain('ModifiedBadge')
    expect(src).not.toContain('field-path="missionClass"')
    expect(src).not.toContain('formatMissionClass')
    expect(src).not.toContain('modified-badge-anchor')
  })
})

// J-R7.31.22 — Rule #34 (Sandbox UX) `window.confirm` removal
// ─────────────────────────────────────────────────────────────────
// Page 1.1 deep-inspection audit (2026-05-24) Finding 2: the page
// reached for the native browser `window.confirm()` dialog when the
// operator picked a smaller stage count that would drop authored
// stages. This violated Rule #34 §1 ("لا confirm dialogs") and §3
// ("التَراجُع سَهل وَ مَوجود في كُلّ مَكان") because:
//   * `window.confirm` blocks the entire JS thread (3D viewer
//     freezes, no concurrent tab switching)
//   * after the operator clicks OK the dropped stages are gone
//     IRREVERSIBLY — no per-field ↺ Revert, no Trash, no snapshot
//   * the friction trains the operator to AVOID experimentation,
//     which is the opposite of the R7.34 sandbox philosophy
//
// J-R7.31.22 replaces the confirm dialog with a snapshot-on-pre-
// mutation + non-blocking 12 s warning toast carrying an "↺ Undo"
// action that restores the dropped stages atomically. These 5
// contracts lock the closure so a future refactor cannot silently
// re-introduce the blocking dialog.
//
// @req SR-DSN-TAXONOMY-002 Rule #34 + Rule #13 + Rule #20

describe('Page11MissionClass — window.confirm removal (J-R7.31.22)', () => {
  it('does NOT call window.confirm() anywhere in the file (code, not comments)', () => {
    const src = readView()
    // The blocking dialog MUST be gone. `window.confirm` is the
    // only path that yields a modal "Are you sure?" — any
    // ad-hoc replacement (e.g. `confirm(...)` without the
    // `window.` prefix, or `globalThis.confirm`) would also be a
    // regression, so we check both shapes.
    //
    // The docblock above `pick()` legitimately mentions
    // `window.confirm()` to document the J-R7.31.22 history
    // (so a future grep finds the closure note). Strip JS-style
    // comments before the negative assertion so the history is
    // preserved without tripping the guard.
    const codeOnly = src
      .replace(/\/\*[\s\S]*?\*\//g, '') // strip /* ... */ blocks
      .replace(/<!--[\s\S]*?-->/g, '')   // strip <!-- ... --> blocks
      .replace(/\/\/.*$/gm, '')           // strip // single-line
    expect(codeOnly).not.toContain('window.confirm')
    expect(codeOnly).not.toMatch(/\bconfirm\s*\(/)
  })

  it('imports useToastStore for the in-flow Undo affordance', () => {
    const src = readView()
    // The replacement uses the global toast store. Locked import
    // path so a parallel/local fork doesn't sneak in (Rule #23).
    expect(src).toMatch(
      /import \{ useToastStore \} from '@\/stores\/useToastStore'/,
    )
    expect(src).toMatch(/const toast = useToastStore\(\)/)
  })

  it('snapshots the pre-mutation draft via deepClone (proxy-safe deep clone)', () => {
    const src = readView()
    // The Undo callback restores `missionClass + stages` atomically
    // — the snapshot MUST be a DEEP clone so future mutations on
    // `vehicle.draft.stages[i].propulsion` (etc.) cannot leak into
    // the snapshot. It MUST use `deepClone` (JSON round-trip), NOT
    // `structuredClone`: `vehicle.draft.stages[i]` is a Vue reactive
    // Proxy and structuredClone throws DataCloneError on a Proxy
    // ("could not be cloned") — a latent runtime crash on the
    // stage-drop path (Rule #31 L1 handler-execution / Rule #15).
    expect(src).toMatch(/from '@\/lib\/deepClone'/)
    expect(src).toMatch(/deepClone\(/)
    expect(src).not.toMatch(/\bstructuredClone\(/)
    // The snapshot helper name is pinned so the toast closure +
    // the Undo callback both grab the same well-known shape.
    expect(src).toMatch(/_snapshotDraftForUndo/)
  })

  it('pushes a warning toast with an "↺ Undo" action when authored data is dropped', () => {
    const src = readView()
    // The toast is `kind: 'warning'` (amber, matches the modified-
    // badge dot colour palette so the operator's eyes naturally
    // link them).
    expect(src).toMatch(/kind:\s*['"]warning['"]/)
    // The Undo affordance label is pinned — the ↺ glyph signals
    // "go back" non-verbally even in muted accessibility modes. The
    // copy moved to the i18n catalogue (missionClassBody.undo); the
    // .vue binds the key, the EN catalogue keeps the ↺ glyph.
    expect(src).toMatch(/label:\s*t\('missionClassBody\.undo'\)/)
    expect(readMessages()).toMatch(/↺\s*Undo/)
    // The action object MUST be passed (Rule #34 §3 — in-flow
    // revert is mandatory for destructive ops).
    expect(src).toMatch(/action:\s*\{/)
  })

  it('Undo callback calls vehicle.restoreFromSnapshot({ missionClass, stages })', () => {
    const src = readView()
    // The Undo restores BOTH fields atomically via the dedicated
    // J-R7.31.22 action — NOT via the generic `update()` path
    // (which the J-R7.7.5.14 contract above forbids for direct
    // `missionClass` writes).
    //
    // The dedicated action:
    //   * honours the J-R7.31.5 signed-draft guard,
    //   * replicates the Rule #13 invariant check from
    //     `setMissionClass` so a malformed snapshot surfaces
    //     immediately in dev/test,
    //   * makes the intent explicit (restore a verified snapshot,
    //     not a free-form `missionClass` write) so the strict
    //     "no `vehicle.update({missionClass: ...})`" guard above
    //     stays in force.
    //
    // The snapshot is re-cloned at apply time so future toasts
    // sharing the same closure reference cannot mutate the new
    // draft state (Rule #20 determinism).
    expect(src).toMatch(/vehicle\.restoreFromSnapshot\(\s*\{/)
    expect(src).toMatch(/missionClass:\s*snapshot\.missionClass/)
    expect(src).toMatch(/stages:\s*snapshot\.stages\.map\(\(\s*s\s*\)\s*=>\s*deepClone\(\s*s\s*\)\s*\)/)
  })
})

// J-FIX-PAGE11-VERTICAL-GAP — effect-panel contracts (Rule #94 + Rule #88)
// ─────────────────────────────────────────────────────────────────
// User-reported visual evaluation (2026-06-08): the left column ended
// at the radio grid (~220 px) while the right column carried the 3D
// viewer + 6 design-constraint badges (~700 px). The ~480 px vertical
// gap read as "half empty on the left, dense on the right" — Rule #94
// condition #4 (cognitive load) was nominally satisfied but the
// operator's eye had no anchor in the lower-left quadrant.
//
// Fix surfaces the SAME data `pick()` already snapshots for the
// post-click Undo toast (`hasAuthoredData` + current stages list) as
// a pre-click context panel below the radios. Six contracts pin the
// closure so a future refactor cannot silently drop the panel or
// duplicate the `hasAuthoredData` predicate.
//
// @req SR-DSN-TAXONOMY-002 Rule #94 + Rule #88 + Rule #23

describe('Page11MissionClass — stage-effect panel (J-FIX-PAGE11-VERTICAL-GAP)', () => {
  it('exposes the effect panel section with the canonical testid', () => {
    const src = readView()
    // Downstream Playwright + future mount tests grab onto these
    // literals — pinning the testids prevents a refactor from
    // silently breaking the integration surface.
    expect(src).toContain('data-testid="mission-class-effect-panel"')
    expect(src).toContain('data-testid="mission-class-effect-stages"')
  })

  it('renders the panel only when the draft has stages (no empty UI)', () => {
    const src = readView()
    // The `v-if="hasStages"` guard avoids rendering a blank panel
    // for fresh drafts whose stages array is empty (e.g. during the
    // tiny window between `ensureCreated()` and the first
    // `setMissionClass` reconciliation). Rule #94 condition #1 —
    // a "reasonable starting point" means hiding the panel until
    // there's something to show.
    expect(src).toMatch(/v-if="hasStages"/)
    expect(src).toMatch(/const hasStages = computed\(/)
    expect(src).toMatch(/stageEntries\.value\.length > 0/)
  })

  it('builds stageEntries from vehicle.draft.stages (single source of truth)', () => {
    const src = readView()
    // The panel reads from the SAME draft.stages the store
    // reconciles via setMissionClass — no parallel state, no local
    // cache (Rule #23 single source of truth, Rule #20 determinism:
    // the panel + the toast drop-detection observe the same array).
    expect(src).toMatch(/const stageEntries = computed\(/)
    expect(src).toMatch(/vehicle\.draft\.stages\.map\(/)
    // Each entry carries its 0-based index (renders as 1-based in
    // the template), the resolved label (falling back to the
    // canonical stageFallback i18n key for unnamed stages), and the
    // authored flag (reusing the SAME hasAuthoredData predicate
    // pick() runs for Undo-toast drop detection — Rule #23).
    expect(src).toMatch(/authored:\s*hasAuthoredData\(stage\)/)
  })

  it('reuses hasAuthoredData (no duplicate predicate)', () => {
    const src = readView()
    // Rule #23 — the panel MUST reuse the same predicate the
    // pre-existing pick() flow runs for Undo-toast drop detection.
    // Defining a sibling predicate would let the two surfaces drift
    // (panel claims a stage is authored, toast says it isn't — or
    // vice-versa — a Rule #38 inspection-verdict honesty violation).
    // The predicate is declared exactly ONCE in the source.
    const decl = src.match(/function hasAuthoredData\s*\(/g) ?? []
    expect(decl.length).toBe(1)
  })

 it('does NOT duplicate the stage count in the panel header (J-FIX-PAGE11-COUNT-DEDUP, 2026-06-08)', () => {
 const src = readView()
 const messages = readMessages()
 // User-reported visual evaluation (2026-06-08): the header carried
 // a `{count} stage(s)` chip on the right that duplicated the
 // SAME scalar already shown by (a) the selected radio card's
 // `c.staging` badge (e.g. "1 stage") and (b) the row count of
 // the numbered `<ol>` below the header. Three places, one fact —
 // Rule #15 root-cause discipline says delete the duplicate, do
 // not paper over it.
 //
 // After the fix the source must NOT carry:
 // * the `stageCountLabel` computed (Rule #44 — no dead code),
 // * any `t()` call against the three `summary{1,2,N}` i18n
 // keys (Rule #44 — no orphan i18n consumers),
 // * the keys themselves in either catalogue declared as
 // values (Rule #14 — atomic EN + AR removal so AR ⊆ EN
 // parity is preserved).
 //
 // The regexes target EXECUTABLE references only (declarations
 // / interpolations / `t()` calls / `key:` value pairs) — they
 // do not false-positive on the explanatory comments that
 // legitimately mention the removed symbols for historical
 // discoverability (Rule #22 — comments document the "why" of
 // structural changes; the test should not punish that).
 //
 // The count survives implicitly via the numbered `<ol>` row
 // count + the selected card's existing staging chip — operator
 // never sees the same scalar twice in the same eye-region.
 expect(src).not.toMatch(/const\s+stageCountLabel\b/)
 expect(src).not.toMatch(/\{\{\s*stageCountLabel\s*\}\}/)
 expect(src).not.toMatch(
 /t\(\s*['"]missionClassBody\.effect\.summary(1|2|N)['"]/,
 )
 // Catalogue side — `key: 'value',` shape (with optional space
 // before the colon). The historical comments use backticks
 // around the key names (`summary{1,2,N}` or `\`summary1\``)
 // which do not match this strict `key:` pattern.
 expect(messages).not.toMatch(/^\s*summary1\s*:/m)
 expect(messages).not.toMatch(/^\s*summary2\s*:/m)
 expect(messages).not.toMatch(/^\s*summaryN\s*:/m)
 // The heading itself stays — the panel still announces what
 // the list represents.
 expect(src).toContain("t('missionClassBody.effect.heading')")
 })

  it('renders the authored chip + hint copy via the effect.* i18n keys', () => {
    const src = readView()
    // The chip surfaces on stages carrying non-default propulsion /
    // mass / aero / thermal / canard data — a Rule #88 disclosure
    // placed right next to the stage entry (not in a peripheral
    // banner) so the operator sees what's at risk in their natural
    // reading flow.
    expect(src).toContain("t('missionClassBody.effect.heading')")
    expect(src).toContain("t('missionClassBody.effect.authored')")
    expect(src).toContain("t('missionClassBody.effect.hint')")
    const messages = readMessages()
    // Belt-and-braces — the four operator-visible keys must exist
    // in the EN catalogue (the AR catalogue mirror is locked at the
    // module level by the page-bodies catalogue parity audit).
    expect(messages).toMatch(/heading:\s*["']Current stages["']/)
    expect(messages).toMatch(/authored:\s*["']authored["']/)
    expect(messages).toMatch(/hint:\s*["']Pick a different option above/)
  })

  it('discloses the two-stage configuration-snapshot contract beside the stages', () => {
    const src = readView()
    const messages = readMessages()
    expect(src).toContain('data-testid="two-stage-snapshot-contract"')
    expect(src).toMatch(
      /vehicle\.draft\.missionClass === 'two-stage' && stageEntries\.value\.length === 2/,
    )
    expect(src).toContain(
      "t('missionClassBody.effect.twoStageSnapshotContract')",
    )
    expect(messages).toContain('Mass, CG, and inertia are never added')
    expect(messages).toContain('لا تُجمع الكتلة أو CG أو العزوم')
  })
})

// J-FIX-PAGE11-PREVIEW — stage-switch preview panel (Rule #94 + Rule #88 + Rule #23)
// ─────────────────────────────────────────────────────────────────
// User-reported visual evaluation (2026-06-08): the operator only
// learns the CONSEQUENCES of a mission-class switch AFTER the click
// (via the Undo toast). The CURRENT STAGES panel above shows what
// exists right now, not what each hover option would produce.
//
// Fix surfaces the SAME `setMissionClass` reconciliation math as a
// HOVER / FOCUS preview so the operator sees "Two-stage will keep
// Booster + add Sustainer" BEFORE clicking. Wires Rule #94 #2
// (immediate feedback on intent, not commit) + #3 (destructive ops
// named before commit) + #5 (mental model — radio hover ⇄
// resulting stages visualised). Rule #88 (panel sits below CURRENT
// STAGES, same visual region). Rule #23 (reuses hasAuthoredData +
// existing i18n keys, no parallel state).
//
// Eight contracts pin the closure so a future refactor cannot
// silently drop the preview panel, fork the staging math, or strip
// the keyboard / orphan / signed guards.
//
// @req SR-DSN-TAXONOMY-002 Rule #94 + Rule #88 + Rule #23

describe('Page11MissionClass — preview panel (J-FIX-PAGE11-PREVIEW)', () => {
  it('exposes the preview panel + stages testids', () => {
    const src = readView()
    // Downstream Playwright + future mount tests grab onto these
    // literals — pinning the testids prevents a refactor from
    // silently breaking the integration surface.
    expect(src).toContain('data-testid="mission-class-preview-panel"')
    expect(src).toContain('data-testid="mission-class-preview-stages"')
  })

  it('tracks hover/focus via a `hoveredClass` ref (typed MissionClass | null)', () => {
    const src = readView()
    // Pin the reactive primitive + its import so a refactor to
    // `reactive({})` (which would break SSR + the v-if reactivity
    // model the panel relies on) trips immediately.
    expect(src).toContain("import { computed, inject, ref")
    expect(src).toMatch(/const hoveredClass = ref<MissionClass \| null>/)
  })

  it('attaches @mouseenter + @mouseleave + @focus + @blur to every radio', () => {
    const src = readView()
    // BOTH pointer and keyboard intent must drive the preview —
    // pointer-only would skip keyboard users; focus-only would
    // skip mouse users who do not tab-navigate ambiguously.
    expect(src).toMatch(/@mouseenter="handleHoverEnter\(c\.value\)"/)
    expect(src).toMatch(/@mouseleave="handleHoverLeave\(c\.value\)"/)
    expect(src).toMatch(/@focus="handleHoverEnter\(c\.value\)"/)
    expect(src).toMatch(/@blur="handleHoverLeave\(c\.value\)"/)
  })

  it('builds preview from hoveredClass + draft.stages (no parallel state)', () => {
    const src = readView()
    // Single source of truth: the preview reads from `draft.stages`
    // directly, no local cache. Rule #23 + Rule #20 — the panel and
    // the toast drop-detection observe the same array.
    expect(src).toMatch(/const preview = computed<PreviewData \| null>/)
    expect(src).toMatch(/hoveredClass\.value/)
    expect(src).toMatch(/vehicle\.draft\.stages/)
  })

  it('mirrors setMissionClass invariants (multi-stage grow-only, others exact)', () => {
    const src = readView()
    // Single-stage / two-stage → target = exact CLASS_META count.
    // Multi-stage → target = max(currentCount, CLASS_META count)
    // i.e. grow-only (never shrinks). This MUST mirror
    // useVehicleStore.setMissionClass — the test pins both
    // branches so a future refactor that splits one of them
    // (e.g. dropping the multi-stage grow-only guard) trips here.
    expect(src).toMatch(/Math\.max\(currentCount, meta\.numStages\)/)
    expect(src).toMatch(/target === 'multi-stage'/)
    expect(src).toMatch(/CLASS_META\[target\]/)
  })

  it('reuses hasAuthoredData (no duplicate predicate — Rule #23)', () => {
    const src = readView()
    // Rule #23 — the predicate MUST be declared exactly ONCE so
    // the preview panel, the effect panel, and the Undo-toast
    // drop-detection cannot drift apart on "is this stage
    // authored?" (Rule #38 inspection-verdict honesty).
    const decl = src.match(/function hasAuthoredData\s*\(/g) ?? []
    expect(decl.length).toBe(1)
    // The preview computed uses the SAME predicate for both the
    // preserved-stage authored chip AND the dropped-stage authored
    // flag (hasAuthoredDrop). Pinned at the call sites.
    expect(src).toMatch(/authored: hasAuthoredData\(s\)/)
  })

  it('hides the preview when hover === current OR orphan OR signed', () => {
    const src = readView()
    // The preview computed has FOUR early-return gates:
    //   1. target === null (idle, no hover)
    //   2. target === vehicle.draft.missionClass (hover same as current)
    //   3. isOrphan(target) (Rule #16 — pick() would refuse)
    //   4. isSigned.value (Rule #31 — pick() would refuse)
    // The panel's v-if mirrors the data gate (returns null → panel
    // hidden). Pinned at both the computed gates AND the v-if so a
    // refactor that drops any one of them trips here.
    expect(src).toMatch(/if \(target === null\) return null/)
    expect(src).toMatch(/if \(target === vehicle\.draft\.missionClass\) return null/)
    expect(src).toMatch(/if \(isOrphan\(target\)\) return null/)
    expect(src).toMatch(/if \(isSigned\.value\) return null/)
    expect(src).toMatch(/v-if="preview"/)
    // The hover handler ALSO mirrors the gates (defence in depth —
    // a focus event on a disabled button cannot sneak through).
    expect(src).toMatch(/function handleHoverEnter\(/)
    expect(src).toMatch(/if \(isSigned\.value\) return\b/)
    expect(src).toMatch(/if \(isOrphan\(value\)\) return\b/)
  })

  it('uses freshStageName helper mirroring makeFreshStage (Booster/Sustainer/Stage N)', () => {
    const src = readView()
    // Pin the indirection so a future rename in `makeFreshStage`
    // (vehicle.ts:341-343) requires updating ONE place here. The
    // helper routes through the i18n catalogue so RTL operators
    // see Arabic stage names in the preview.
    expect(src).toMatch(/function freshStageName\s*\(/)
    expect(src).toContain("missionClassBody.preview.boosterName")
    expect(src).toContain("missionClassBody.preview.sustainerName")
    // Index-3+ stages fall back to the shared stageFallback key
    // (same one the effect panel uses for unnamed stages).
    expect(src).toMatch(/t\('missionClassBody\.stageFallback'/)
  })

  it('registers the preview.* i18n keys in the EN + AR catalogues', () => {
    const messages = readMessages()
    // EN — operator-visible keys pinned via literal regex so a
    // typo in the heading template, count words, chip tags, or
    // hint variants trips immediately.
    expect(messages).toMatch(/heading:\s*["']Preview: \{target\}["']/)
    expect(messages).toMatch(/kept:\s*["']kept["']/)
    expect(messages).toMatch(/added:\s*["']new["']/)
    expect(messages).toMatch(/drop:\s*["']drop["']/)
    expect(messages).toMatch(/dropAuthored:\s*["']drop · authored["']/)
    expect(messages).toMatch(/boosterName:\s*["']Booster["']/)
    expect(messages).toMatch(/sustainerName:\s*["']Sustainer["']/)
    expect(messages).toMatch(/hintIdentity:\s*["']No structural change/)
    expect(messages).toMatch(/hintGrow:\s*["']New stages start/)
    expect(messages).toMatch(/hintDrop:\s*["']Tail stages are placeholders/)
    expect(messages).toMatch(/hintDropAuthored:\s*["']Authored data on dropped/)
    // AR mirror — every operator-visible key has an Arabic
    // counterpart. The page-bodies catalogue parity gate locks
    // the structural mirror; these literals lock the content.
    expect(messages).toMatch(/معاينة: \{target\}/)
    expect(messages).toMatch(/المرحلة الأولى/) // boosterName
    expect(messages).toMatch(/المرحلة الثانية/) // sustainerName
  })
})
