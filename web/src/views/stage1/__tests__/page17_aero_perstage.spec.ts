/**
 * Page 1.7 (Aerodynamics) per-stage authoring contract.
 *
 * Phase E introduced per-stage aero preset tabs via
 * `usePerStageAuthoring<AerodynamicsSpec>('aerodynamics')`. Phase F.13a
 * closed the catalog runtime aero swap (J-R7.11.13a ✅). The wizard-blank
 * per-stage preset wire was closed in the Rule #16 session.
 *
 * This suite asserts:
 *
 *   1. The page imports + renders StageTabPicker.
 *   2. Per-stage authoring uses the shared `usePerStageAuthoring` composable.
 *   3. patchAero routes per-stage keys through the composable and
 *      rocket-level keys directly to draft.aerodynamics.
 *   4. The banner states that stage-owned custom tables reach the swap.
 *   5. The patch() helper delegates to patchAero.
 *
 * @req SR-DSN-MULTISTAGE-AERO-001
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

// J-I18N.PAGE-BODIES-2c — the honest-scope banner prose migrated into
// the i18n catalogue (`aeroBody.perStageBanner`).
function readMessages(): string {
  return readFileSync(resolve(WEB_ROOT, 'src/i18n/messages.ts'), 'utf-8')
}

describe('Page17Aerodynamics.vue per-stage contract', () => {
  const src = readSrc('src/views/stage1/Page17Aerodynamics.vue')
  const messages = readMessages()

  it('imports StageTabPicker', () => {
    expect(src).toMatch(/import StageTabPicker from ["']@\/components\/wizard\/StageTabPicker\.vue["']/)
  })

  it('renders <StageTabPicker> in the template with v-model="activeStageIdx"', () => {
    expect(src).toMatch(/<StageTabPicker[\s\S]*?v-model="activeStageIdx"/)
  })

  it('uses usePerStageAuthoring composable for multistage gate + active aero', () => {
    expect(src).toMatch(/usePerStageAuthoring<AerodynamicsSpec>\(["']aerodynamics["']\)/)
  })

  it('patchAero routes every stage-owned aero deck field via the composable', () => {
    // J-R7.AERO-CA-PERSTAGE closure (2026-05-23) — `caMultiplier`
    // rejoined PER_STAGE_KEYS now that `useSimStore` forwards each
    // stage's value as `stages_override[].ca_multiplier` and
    // `presets.py::build_simulator_with_aero_report` consumes it via
    // both per-stage swap branches (catalog Tier 1 + wizard-blank
    // Tier 1). Closes MOCK_DEBT::wizard-per-stage-ca-multiplier.
    expect(src).toMatch(/PER_STAGE_KEYS[\s\S]*?"preset"[\s\S]*?"csvFilename"[\s\S]*?"csvGrid"[\s\S]*?"aeroTableOverrides"[\s\S]*?"dampingUnits"[\s\S]*?"caMultiplier"/)
    expect(src).toMatch(/patchShared\(p\)/)
  })

  it('renders a banner that promises stage-owned custom tables', () => {
    expect(src).toMatch(/data-testid="aero-perstage-banner"/)
    expect(src).toMatch(/t\(["']aeroBody\.perStageBanner["']\)/)
    expect(messages).toMatch(/Each stage owns its catalog choice or custom aerodynamic tables/)
    expect(messages).toMatch(/تمتلك كل مرحلة اختيار الكتالوج أو جداول الديناميكا الهوائية المخصصة الخاصة بها/)
    expect(messages).not.toMatch(/wizard-per-stage-aero-csv-upload/)
  })

  it('patch() helper delegates to patchAero', () => {
    expect(src).toMatch(/function patch\(p:[\s\S]*?\)\s*\{[\s\S]*?patchAero\(p\)/)
  })

  it('stageAuthored computed is destructured from usePerStageAuthoring', () => {
    expect(src).toMatch(/stageAuthored/)
    expect(src).toMatch(/:authored-flags="stageAuthored"/)
  })

  // ─────────────────────────────────────────────────────────────────────
  // Rule #16 closure (2026-05-23) — per-stage finLocation reactivity.
  //
  // Pre-fix the resync watchEffect only re-derived the active stage's
  // preset. Tests below lock the new shape: the effect MUST walk every
  // stage when multistage, and the helper MUST honour custom-csv / empty
  // overrides per stage so the operator's explicit choices aren't
  // silently overwritten.
  // ─────────────────────────────────────────────────────────────────────
  it('resync watchEffect iterates every stage in multi-stage drafts', () => {
    expect(src).toMatch(/if\s*\(\s*multistage\.value\s*\)/)
    expect(src).toMatch(/vehicle\.draft\.stages\.map\(\s*\(\s*s/)
  })

  it('resync watchEffect skips custom-csv / empty per-stage overrides', () => {
    expect(src).toMatch(/a\.preset\s*===\s*["']custom-csv["']\s*\|\|\s*a\.preset\s*===\s*["']empty["']/)
  })

  // ─────────────────────────────────────────────────────────────────────
  // Rule #23 closure (2026-05-23) — clampCaMultiplier helper.
  //
  // Pre-fix the CA multiplier @input handler had the Math.min/Math.max
  // / parseFloat boilerplate inline; sibling fields (cone, spin rate,
  // diameter, Magnus, damping) all used dedicated `clamp*` helpers.
  // Lock the new shape so future inputs follow the same pattern.
  // ─────────────────────────────────────────────────────────────────────
  it('clampCaMultiplier helper is declared and used by the @input handler', () => {
    expect(src).toMatch(/function clampCaMultiplier\(raw: string\): number/)
    expect(src).toMatch(/clampCaMultiplier\([\s\S]*?\(\$event\.target as HTMLInputElement\)\.value/)
  })

  it('clampCaMultiplier respects the server Pydantic [0.1, 10.0] range', () => {
    // Static-source verification: the clamp constants must match the
    // server-side Pydantic validator so the wizard never sends a value
    // that produces a 422 + opaque rejection.
    expect(src).toMatch(/clampCaMultiplier[\s\S]*?Math\.min\(10\.0,\s*Math\.max\(0\.1/)
  })
})
