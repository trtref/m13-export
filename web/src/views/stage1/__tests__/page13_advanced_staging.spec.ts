/**
 * J-R7.11.14 Phase F.14 — Advanced-staging UI controls contract.
 *
 * Closes `MOCK_DEBT::v3-stage-schema-ui-controls`. Phase B added 4
 * schema fields (role, separationMode, physical separation device)
 * to StageSpec; before Phase F.14 only the catalog YAML migration
 * authored them — wizard operators had no UI. Phase F.14 exposes all
 * 4 in a collapsible "Advanced staging" section on every per-stage
 * card of Page 1.3 (visible only when stages.length >= 2).
 *
 * @req SR-DSN-MULTISTAGE-UI-V3-001
 */
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const WEB_ROOT = resolve(__dirname, '..', '..', '..', '..')

function readSrc(rel: string): string {
  return readFileSync(resolve(WEB_ROOT, rel), 'utf-8')
}

// J-I18N.PAGE-BODIES-2c — Page 1.3 visible copy migrated to the i18n
// catalogue (`stagesBody` namespace). Source-text contracts that pinned
// rendered literals now assert the `t()` binding in the .vue + the EN
// literal in messages.ts.
function readMessages(): string {
  return readFileSync(resolve(WEB_ROOT, 'src/i18n/messages.ts'), 'utf-8')
}

describe('Phase F.14 — Page13Stages.vue Advanced staging contract', () => {
  const src = readSrc('src/views/stage1/Page13Stages.vue')
  const messages = readMessages()

  it('imports StageRole + StageSeparationMode types', () => {
    expect(src).toMatch(
      /import type \{[\s\S]*?StageRole,[\s\S]*?StageSeparationMode,[\s\S]*?\} from ["']@\/types\/vehicle["']/,
    )
  })

  it('declares STAGE_ROLES constant with 8 enum values', () => {
    expect(src).toMatch(
      /STAGE_ROLES[\s\S]*?["']boost["'][\s\S]*?["']sustain["'][\s\S]*?["']cruise["'][\s\S]*?["']terminal["'][\s\S]*?["']coast["'][\s\S]*?["']payload_bus["'][\s\S]*?["']spacer["'][\s\S]*?["']kick_motor["']/,
    )
  })

  it('declares SEPARATION_MODES with 5 modes + mock_debt pointers for runtime-deferred ones', () => {
    expect(src).toMatch(
      /SEPARATION_MODES[\s\S]*?["']cold["'][\s\S]*?["']hot["'][\s\S]*?["']fairing["'][\s\S]*?["']mirv["'][\s\S]*?["']parallel["']/,
    )
    // J-R7.31.29 (2026-05-25) — `hot-staging-thrust-overlap` was CLOSED
    // in J-R7.11.7 Phase F.7 (2026-05-22). The Page 1.3 mock_debt
    // pointer is now `null` (the runtime supports hot staging via
    // Python-side sum-of-curves merge). The other 3 deferred-runtime
    // modes (fairing / mirv / parallel) still carry their pointers.
    expect(src).not.toMatch(/mock_debt:\s*["']hot-staging-thrust-overlap["']/)
    expect(src).toMatch(/mock_debt:\s*["']fairing-mass-only-event["']/)
    expect(src).toMatch(/mock_debt:\s*["']mirv-payload-bus-runtime["']/)
    expect(src).toMatch(/mock_debt:\s*["']strap-on-parallel-separation["']/)
  })

  it('hot staging hint copy reflects J-R7.11.7 closure (no stale clamp claim)', () => {
    // J-R7.31.29 — pre-fix the `hot` mode hint said "Clamped to 0
    // today (MOCK_DEBT::hot-staging-thrust-overlap → J-R7.11.7)"
    // which had been stale for 4 days. The new copy reflects reality:
    // sum-of-curves merge wired; overlap window honoured.
    expect(src).not.toMatch(
      /Clamped to 0 today.{0,80}hot-staging-thrust-overlap/,
    )
    expect(src).toMatch(/sum-of-curves/i)
    expect(src).toMatch(/J-R7\.11\.7/)
  })

  // J-R7.31.30 (2026-05-25) — Page 1.3 UI polish batch (G7+G8+G9+G10).
  // The 4 contracts below pin the 4 fixes so future refactors can't
  // regress them silently.

  it('G7 — explicit "Design-time only" badge surfaces canard scope', () => {
    // Pre-fix the scope-limitation was buried in a 6-line footer
    // below the canard inputs. The new badge sits ABOVE the inputs
    // (operator-first) with amber styling + MOCK_DEBT pointer.
    expect(src).toMatch(/data-testid=.{1,40}canard-scope-badge/)
    expect(src).toMatch(/t\(["']stagesBody\.designTimeOnly["']\)/)
    expect(messages).toMatch(/Design-time only/)
    expect(src).toMatch(/canard-aero-cpp-coefficient-grid/)
    expect(src).toMatch(/J-R7\.7\.5\.25/)
  })

  it('G8 — canRemoveStage uses MISSION_CLASS_STAGE_FLOOR + per-button tooltip', () => {
    // Pre-fix `canRemoveStage` returned false for two-stage UNCONDITIONALLY
    // (operator couldn't remove transient 3rd stage from two-stage flow).
    // New code: the floor is canonical-taxonomy-driven (1/2/3 per mission
    // class) so removal is allowed any time count > floor. The tooltip
    // computed surfaces the floor explanation per-button.
    expect(src).toMatch(/const MISSION_CLASS_STAGE_FLOOR/)
    expect(src).toMatch(/["']single-stage["']:\s*1/)
    expect(src).toMatch(/["']two-stage["']:\s*2/)
    expect(src).toMatch(/["']multi-stage["']:\s*3/)
    expect(src).toMatch(/function removeStageDisabledReason/)
    expect(src).toMatch(/stages\.value\.length > floor/)
    // Per-button wiring on the Trash button
    expect(src).toMatch(/data-testid=.{1,40}stage-\$\{idx\}-remove-button/)
    expect(src).toMatch(/:title=[\s\S]{1,160}removeStageDisabledReason\(idx\)/)
  })

  it('G9 — setRole snapshot + toast + Undo for coast/spacer side-effect', () => {
    // Pre-fix setRole silently rewrote propulsion when role ∈
    // {coast, spacer} (kind→coast, propellant→0, authored thrust/Isp
    // gone). New code mirrors J-R7.31.22: snapshot pre-mutation +
    // immediate apply + 12s toast with ↺ Undo action. Fires ONLY
    // when the side-effect actually mutates data (no-op transitions
    // and metadata-only role changes produce no toast).
    expect(src).toMatch(/import.{0,40}useToastStore/)
    expect(src).toMatch(/const toast = useToastStore\(\)/)
    expect(src).toMatch(/willMutatePropulsion/)
    expect(src).toMatch(/propulsionSnapshot/)
    expect(src).toMatch(/deepClone\(currentPropulsion\)/)
    expect(src).toMatch(/duration:\s*12_000/)
    expect(src).toMatch(/label:\s*t\(["']stagesBody\.undo["']\)/)
    expect(src).toMatch(
      /toast\.success\(\s*t\(["']stagesBody\.propRestored["']/,
    )
    expect(messages).toMatch(/↺ Undo/)
    expect(messages).toMatch(/Propulsion restored/)
  })

  it('G10 — PropulsionComposerPane carries an explicit data-testid', () => {
    // Pre-fix the bridge element had no data-testid so e2e tests had
    // to chain child queries — brittle and high-churn. The new
    // data-testid "page13-propulsion-composer" is the single
    // selector e2e tests need.
    expect(src).toMatch(
      /<PropulsionComposerPane[\s\S]*?data-testid="page13-propulsion-composer"[\s\S]*?\/>/,
    )
  })

  it('ignition-delay negative-value message reflects J-R7.11.7 closure', () => {
    // J-R7.31.29 — pre-fix the negative-ignition-delay span said
    // "Clamped to 0 in the runtime today (sum-of-curves deferred —
    // MOCK_DEBT::hot-staging-thrust-overlap → J-R7.11.7)". The
    // contract now: the message names the runtime wiring (sum-of-
    // curves merge in _build_propulsion) + the closure session
    // (J-R7.11.7 Phase F.7). No more "Clamped to 0" or "deferred"
    // pointing at the hot-staging MOCK_DEBT entry (which is closed).
    //
    // Three strip passes — keep the contract on the RENDERED template,
    // not on the source-text including docs / inline closure history:
    //   1. Strip HTML `<!-- ... -->` comments so the J-R7.31.29
    //      closure-context comment (which deliberately quotes the OLD
    //      copy for future readers) doesn't trigger the regex.
    //   2. Strip TS `// ...` line comments — same rationale for the
    //      SEPARATION_MODES[hot] block-comment above the const that
    //      documents the J-R7.31.29 closure history with the OLD copy
    //      embedded.
    //   3. The `parallel` mode hint still legitimately says "sum-of-
    //      curves deferred" pointing at strap-on-parallel-separation
    //      (still open). We pin the contract specifically on the
    //      hot-staging-thrust-overlap text — that entry IS closed.
    const stripped = src
      .replace(/<!--[\s\S]*?-->/g, '')
      .replace(/^\s*\/\/.*$/gm, '')
    expect(stripped).not.toMatch(/Clamped to 0 in the runtime today/)
    expect(stripped).not.toMatch(/hot-staging-thrust-overlap/)
    expect(messages).toMatch(/Runtime merges both thrust curves/)
    expect(src).toMatch(/_build_propulsion/)
  })

  it('renders Advanced staging block gated on multistage', () => {
    expect(src).toMatch(
      /<details[\s\S]*?v-if="multistage"[\s\S]*?t\(["']stagesBody\.advancedStaging["']\)/,
    )
    expect(messages).toMatch(/Advanced staging/)
  })

  it('multistage computed gates on stages.length >= 2', () => {
    expect(src).toMatch(
      /multistage\s*=\s*computed\(\(\)\s*=>\s*stages\.value\.length\s*>=\s*2\)/,
    )
  })

  it('exposes role select with data-testid', () => {
    expect(src).toMatch(/data-testid="`stage-\$\{idx\}-role`"/)
    // The role `<select>` @change calls the dedicated `setRole(idx, …)`
    // handler (which internally does `patchStage(idx, { role })`), not an
    // inline patchStage — assert the template handler the operator triggers.
    expect(src).toMatch(/setRole\([\s\S]{1,160}idx,[\s\S]{1,160}\(\(\$event/)
  })

  it('exposes separation-mode select hidden on the final stage', () => {
    expect(src).toMatch(/data-testid="`stage-\$\{idx\}-separation-mode`"/)
    expect(src).toMatch(/v-if="idx < stages\.length - 1"/)
  })

  it('renders MOCK_DEBT warning under selected non-runtime separation mode', () => {
    expect(src).toMatch(
      /data-testid="`stage-\$\{idx\}-separation-mode-warning`"/,
    )
    // J-I18N — warning copy migrated to `stagesBody.sepModeWarn` with a
    // `{debt}` placeholder fed by the selected mode's mock_debt pointer.
    expect(src).toMatch(/t\(["']stagesBody\.sepModeWarn["'],\s*\{\s*debt:/)
    expect(messages).toMatch(/MOCK_DEBT::\{debt\}/)
  })

  it('does not expose GNC timing controls on the Vehicle page', () => {
    expect(src).not.toMatch(/stage-\$\{idx\}-ignition-delay/)
    expect(src).not.toMatch(/stage-\$\{idx\}-coast-duration/)
    expect(src).not.toMatch(/stage-\$\{idx\}-separation-delay/)
  })

  it('FRG-COMP-007 exposes a complete non-final-stage separation device', () => {
    expect(src).toMatch(/v-if="idx < stages\.length - 1"/)
    expect(src).toMatch(/stage-\$\{idx\}-separation-device/)
    expect(src).toMatch(/stage-\$\{idx\}-separation-thruster-count/)
    expect(src).toMatch(/stage-\$\{idx\}-separation-force/)
    expect(src).toMatch(/separationThrusterMarkers/)
    expect(src).toMatch(
      /thrusterCount\s*\*\s*s\.separationDevice\.forcePerThrusterN/,
    )
    expect(src).toMatch(/separationDeviceSource\(idx\)/)
    expect(messages).toMatch(/physical thruster ring/i)
    expect(messages).toMatch(/حلقة دوافع فعلية/)
  })

  it('FRG-COMP-007 is a primary surface, never hidden inside Advanced staging', () => {
    const deviceSurface = src.indexOf(
      ':data-testid="`stage-${idx}-separation-device`"',
    )
    const advancedDisclosure = src.indexOf(
      ':data-testid="`stage-${idx}-advanced`"',
    )
    expect(deviceSurface).toBeGreaterThan(0)
    expect(advancedDisclosure).toBeGreaterThan(deviceSurface)
    expect(src.slice(deviceSurface, advancedDisclosure)).toMatch(
      /LIVE CONFIG|Live system map|liveSystemMap/,
    )
  })
})

describe('Phase F.12 — PropulsionComposerPane dual-thrust UI', () => {
  const src = readSrc('src/components/wizard/PropulsionComposerPane.vue')

  it('declares onDualThrustToggle helper', () => {
    expect(src).toMatch(
      /function onDualThrustToggle\(idx:\s*number,\s*checked:\s*boolean\)/,
    )
  })

  it('seeds AIM-9-class defaults on first activation', () => {
    expect(src).toMatch(/patch\.boost_thrust_N\s*=\s*30_000/)
    expect(src).toMatch(/patch\.boost_duration_s\s*=\s*1\.0/)
    expect(src).toMatch(/patch\.sustain_thrust_N\s*=\s*5_000/)
    expect(src).toMatch(/patch\.sustain_duration_s\s*=\s*10\.0/)
  })

  it('renders dual-thrust toggle inside solid kind block', () => {
    expect(src).toMatch(
      /data-testid="`propulsion-stage-\$\{idx\}-dual-thrust-toggle`"/,
    )
  })

  it('renders 4 boost/sustain inputs gated on dual_thrust', () => {
    expect(src).toMatch(/v-if="s\.solid\.dual_thrust"/)
    expect(src).toMatch(
      /data-testid="`propulsion-stage-\$\{idx\}-boost-thrust`"/,
    )
    expect(src).toMatch(
      /data-testid="`propulsion-stage-\$\{idx\}-boost-duration`"/,
    )
    expect(src).toMatch(
      /data-testid="`propulsion-stage-\$\{idx\}-sustain-thrust`"/,
    )
    expect(src).toMatch(
      /data-testid="`propulsion-stage-\$\{idx\}-sustain-duration`"/,
    )
  })

  it('documents impulse-weighted derivation in tooltip', () => {
    expect(src).toMatch(/impulse-weighted/)
  })
})

describe('Phase F.12 — SolidStageInput TS schema mirror', () => {
  const src = readSrc('src/api/propulsionPreview.ts')

  it('SolidStageInput carries 5 optional dual-thrust fields', () => {
    expect(src).toMatch(/dual_thrust\?:\s*boolean/)
    expect(src).toMatch(/boost_thrust_N\?:\s*number\s*\|\s*null/)
    expect(src).toMatch(/boost_duration_s\?:\s*number\s*\|\s*null/)
    expect(src).toMatch(/sustain_thrust_N\?:\s*number\s*\|\s*null/)
    expect(src).toMatch(/sustain_duration_s\?:\s*number\s*\|\s*null/)
  })

  it('documents the AIM-9 / AIM-120 / Sparrow tactical SRM signature', () => {
    expect(src).toMatch(/AIM-9[\s\S]*?AIM-120[\s\S]*?Sparrow/)
  })
})
