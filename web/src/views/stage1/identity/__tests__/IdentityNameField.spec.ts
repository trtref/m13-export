/**
 * J-R7.31.20 — Source-shape tests for `IdentityNameField.vue`.
 *
 * Extracted from `Page10Entry.spec.ts::Page10Entry — setName wiring`
 * during the Rule #22 maintainability split that broke the
 * 700-LOC `Page10Entry.vue` into 3 single-concern sub-components.
 * The 4 wiring contracts that pinned the `setName` behaviour move
 * VERBATIM to this file so the sub-component owns its own test
 * surface (Rule #29 essential #5 — every page owns its tests).
 *
 * Contracts pinned (4):
 *   1. Imports the shared `sanitizeName` helper from `@/lib/sanitizeName`
 *      (single source of truth — Bug #1 + J-R7.31.16 closure).
 *   2. `setName` routes user input through `sanitizeName(value)`
 *      before `vehicle.update` (lock the call shape).
 *   3. Does NOT re-declare the regex literal inline (Rule #23 SoT
 *      enforcement — prevents copy-paste-revive of the inline form).
 *   4. Comment block teaches future readers about the hash-poisoning
 *      hazard + cross-references Bug #1 + J-R7.31.16 + J-R7.31.20.
 *
 * @req SR-DSN-VEHICLE-SCHEMA-PARITY-001 Rule #15 + Rule #22 + Rule #23
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const VIEW = resolve(__dirname, '..', 'IdentityNameField.vue')

function readView(): string {
  return readFileSync(VIEW, 'utf-8')
}

describe('IdentityNameField — setName wiring (J-R7.31.16 + J-R7.31.20)', () => {
  it('imports the shared sanitizeName helper from @/lib/sanitizeName', () => {
    const src = readView()
    expect(src).toMatch(
      /import\s+\{\s*sanitizeName\s*\}\s+from\s+'@\/lib\/sanitizeName'/,
    )
  })

  it('setName routes user input through sanitizeName before vehicle.update', () => {
    const src = readView()
    expect(src).toMatch(
      /vehicle\.update\(\s*\{\s*name:\s*sanitizeName\(value\)\s*\}\s*\)/,
    )
  })

  it('does NOT re-declare the regex literal inline (single source of truth)', () => {
    // The inline regex literal `/[\\n\\r\\t\\u200B...]/g` must NOT
    // reappear in this file. If a future contributor pastes it
    // back instead of using `sanitizeName`, this guard trips and
    // forces them to add new categories to the helper instead of
    // forking the allow-list.
    const src = readView()
    expect(src).not.toMatch(/\/\[\\n\\r\\t\\u200B/)
  })

  it('comment block teaches future readers about the hash-poisoning hazard', () => {
    const src = readView()
    expect(src).toMatch(/SHA-256/)
    expect(src).toMatch(/Bug #1/i)
    expect(src).toMatch(/J-R7\.31\.16/)
    expect(src).toMatch(/J-R7\.31\.20/)
    expect(src).toMatch(/Rule #23/)
  })

  it('reads draft state from useVehicleStore (no local state)', () => {
    const src = readView()
    expect(src).toContain('useVehicleStore')
    expect(src).toContain('vehicle.draft.name')
  })

  it('injects wizardSigned ref + short-circuits setName when signed', () => {
    const src = readView()
    expect(src).toMatch(/inject<Ref<boolean>>\('wizardSigned'/)
    expect(src).toMatch(/function setName\([^)]*\)[^{]*\{\s*if \(isSigned\.value\) return/)
  })

  it('disables the <input> when wizardSigned is true', () => {
    const src = readView()
    expect(src).toContain(':disabled="isSigned"')
  })

  it('keeps the signed input readable instead of fading its value', () => {
    const src = readView()
    const inputTag = src.match(/<input[\s\S]*?\/>/)?.[0] ?? ''

    expect(inputTag).toContain('disabled:cursor-not-allowed')
    expect(inputTag).toContain('disabled:border-warning/35')
    expect(inputTag).toContain('disabled:bg-warning/[0.025]')
    expect(inputTag).not.toMatch(/disabled:opacity-/)
  })

  it('renders the input without retired comparison decoration', () => {
    const src = readView()
    expect(src).not.toContain('ModifiedBadge')
    expect(src).not.toContain('field-path="name"')
  })

  it('preserves the wizard-locked element ids + maxlength contract', () => {
    // Lock the input testable surface so Playwright + browser
    // audits keep working unchanged after the J-R7.31.20 split.
    const src = readView()
    expect(src).toMatch(/id="vehicle-name"/)
    expect(src).toMatch(/maxlength="64"/)
  })
})
